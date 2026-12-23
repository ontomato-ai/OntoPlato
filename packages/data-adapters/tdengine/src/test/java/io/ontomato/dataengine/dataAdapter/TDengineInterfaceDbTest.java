package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import io.ontomato.dataengine.dataAdapter.test.SqlInterfaceCompileContract;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.HttpRequestUtil;

/**
 * Real TDengine Interface contract.
 *
 * <p>TDengine 3.3.6 supports Interface unions, branch permissions, aggregation, sorting and
 * pagination. Business-key joins used by Interface relationships require TDengine 3.4.3+; older
 * servers still pass the SQL compilation contract, while relationship execution is skipped.</p>
 */
class TDengineInterfaceDbTest {

	private static final String SERVER_URL = System.getenv("ONTOMATO_TEST_TDENGINE_URL");
	private static final String USER = env("ONTOMATO_TEST_TDENGINE_USER", "root");
	private static final String PASSWORD = env("ONTOMATO_TEST_TDENGINE_PASSWORD", "taosdata");
	private static final InterfaceReadContract.Fixture FIXTURE = InterfaceReadContract.fixture("iface_");

	private static String databaseUrl;
	private static String databaseName;

	private static String env(String name, String fallback) {
		String value = System.getenv(name);
		return value == null || value.isBlank() ? fallback : value;
	}

	@BeforeAll
	static void startDatabase() throws Exception {
		assumeTrue(SERVER_URL != null && !SERVER_URL.isBlank(),
				"ONTOMATO_TEST_TDENGINE_URL is not set; skipping TDengine Interface tests");
		Class.forName("com.taosdata.jdbc.ws.WebSocketDriver");
		Class.forName("com.taosdata.jdbc.TSDBDriver");

		databaseName = "ontomato_iface_" + Long.toString(System.nanoTime(), 36).toLowerCase();
		try (Connection connection = DriverManager.getConnection(SERVER_URL, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("create database " + identifier(databaseName));
		}
		databaseUrl = withDatabase(SERVER_URL, databaseName);
		try (Connection connection = DriverManager.getConnection(databaseUrl, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("create table " + identifier(FIXTURE.airportClass()) + " ("
					+ "ts timestamp, id varchar(64), " + identifier(FIXTURE.airportNameAttr())
					+ " varchar(128), " + identifier(FIXTURE.regionAttr())
					+ " varchar(64), " + identifier(FIXTURE.alertForeignKey()) + " varchar(64))");
			statement.execute("create table " + identifier(FIXTURE.plantClass()) + " ("
					+ "ts timestamp, id varchar(64), " + identifier(FIXTURE.plantNameAttr())
					+ " varchar(128), " + identifier(FIXTURE.regionAttr())
					+ " varchar(64), " + identifier(FIXTURE.alertForeignKey()) + " varchar(64))");
			statement.execute("create table " + identifier(FIXTURE.alertClass())
					+ " (ts timestamp, id varchar(64), severity varchar(64))");
			statement.execute("insert into " + identifier(FIXTURE.airportClass()) + " values "
					+ "('2020-01-01 00:00:00','a1','Alpha','east','al_high') "
					+ "('2020-01-02 00:00:00','a2','SecretAirport','west','al_low')");
			statement.execute("insert into " + identifier(FIXTURE.plantClass()) + " values "
					+ "('2020-01-01 00:00:00','p1','Gamma','west','al_high') "
					+ "('2020-01-02 00:00:00','p2','SecretPlant','east','al_low')");
			statement.execute("insert into " + identifier(FIXTURE.alertClass()) + " values "
					+ "('2020-01-01 00:00:00','al_high','high') "
					+ "('2020-01-02 00:00:00','al_low','low')");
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

	private TDengineAdapter adapter(Map<String, Object> model) {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", databaseUrl);
		connection.put("user", USER);
		connection.put("password", PASSWORD);
		return new TDengineAdapter(connection, model);
	}

	private static UserDataPermission permission() {
		UserDataPermission permission = new UserDataPermission();
		permission.setFullData(false);
		permission.addRowPermission("member", FIXTURE.airportClass(),
				"{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"east\"}]}");
		permission.addRowPermission("member", FIXTURE.plantClass(),
				"{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"west\"}]}");
		permission.addRowPermission("member", FIXTURE.alertClass(),
				"{\"operator\":\"logic\",\"and\":[{\"field\":\"severity\",\"operator\":\"=\",\"value\":\"high\"}]}");
		return permission;
	}

	private static JSONObject execute(
			TDengineAdapter adapter, Map<String, Object> model, String dsl, UserDataPermission permission) {
		DslExecutionResult[] results = HttpRequestUtil.executeDsl(
				new DataRagConfig(),
				adapter,
				"[" + dsl + "]",
				"tdengine-interface",
				false,
				model,
				null,
				permission,
				DslExecutionMode.OPTIMIZED,
				"test");
		DslExecutionResult result = results[1];
		assertTrue(!result.failed(), result.failure() == null ? null : result.failure().cause().toString());
		assertNotNull(result.data());
		return result.data();
	}

	private static com.alibaba.fastjson2.JSONArray answer(JSONObject result) {
		return result.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
	}

	@Test
	void compilesInterfaceUnionsAndMappedRelationships() throws Exception {
		SqlInterfaceCompileContract.verify(adapter(FIXTURE.model()), FIXTURE);
	}

	@Test
	void readsUnionPagesFiltersPermissionsAndAggregatesAgainstRealTdengine() throws Exception {
		Map<String, Object> model = FIXTURE.model();
		UserDataPermission permission = permission();

		com.alibaba.fastjson2.JSONArray page = answer(execute(adapter(model), model, """
				{
				  "problem":"Facilities",
				  "answer":{"steps":[{
				    "graph":{"patterns":[{"objects":[
				      {"idx":0,"variable":"facility","class":"Facility"}
				    ]}]},
				    "output":{"to_user":true,
				      "fields":[
				        {"variable":"facility","field":"__ontomato_class","as":"class"},
				        {"variable":"facility","field":"__ontomato_key","as":"key"},
				        {"variable":"facility","field":"name","as":"name"},
				        {"variable":"facility","field":"region","as":"region"}
				      ],
				      "sort":{"fields":[{"variable":"facility","field":"name","order":"asc"}]},
				      "limit":{"count":2,"offset":0}
				    }
				  }]}
				}
				""", permission));
		assertEquals(List.of("Alpha", "Gamma"),
				page.stream().map(value -> JSONObject.from(value).getString("name")).toList());
		assertEquals(Set.of(FIXTURE.airportClass(), FIXTURE.plantClass()),
				page.stream().map(value -> JSONObject.from(value).getString("class"))
						.collect(Collectors.toSet()));
		assertTrue(page.stream().noneMatch(
				value -> JSONObject.from(value).getString("name").startsWith("Secret")));

		JSONObject secondPage = execute(adapter(model), model, """
				{
				  "problem":"Facilities page 2",
				  "answer":{"steps":[{
				    "graph":{"patterns":[{"objects":[
				      {"idx":0,"variable":"facility","class":"Facility"}
				    ]}]},
				    "output":{"to_user":true,
				      "fields":[
				        {"variable":"facility","field":"__ontomato_class","as":"class"},
				        {"variable":"facility","field":"__ontomato_key","as":"key"},
				        {"variable":"facility","field":"name","as":"name"}
				      ],
				      "sort":{"fields":[{"variable":"facility","field":"name","order":"asc"}]},
				      "limit":{"count":1,"offset":1}
				    }
				  }]}
				}
				""", permission);
		assertEquals(List.of("Gamma"),
				answer(secondPage).stream().map(value -> JSONObject.from(value).getString("name")).toList());

		JSONObject aggregate = execute(adapter(model), model, """
				{
				  "problem":"Facilities by region",
				  "answer":{"steps":[{
				    "graph":{"patterns":[{"objects":[
				      {"idx":0,"variable":"facility","class":"Facility"}
				    ]}]},
				    "output":{"to_user":true,
				      "fields":[
				        {"variable":"facility","field":"region","as":"region"},
				        {"variable":"facility","field":"__ontomato_key","function":"count","as":"total"}
				      ],
				      "group_by":{"fields":[{"variable":"facility","field":"region"}]},
				      "sort":{"fields":[{"variable":"facility","field":"region","order":"asc"}]}
				    }
				  }]}
				}
				""", permission);
		assertEquals(Set.of("east", "west"),
				answer(aggregate).stream().map(value -> JSONObject.from(value).getString("region"))
						.collect(Collectors.toSet()));

		UserDataPermission fieldPermission = permission();
		FieldPermission airport = new FieldPermission(FIXTURE.airportClass());
		airport.setVisibleFields(Set.of("id", FIXTURE.airportNameAttr(), FIXTURE.regionAttr()));
		FieldPermission plant = new FieldPermission(FIXTURE.plantClass());
		plant.setVisibleFields(Set.of("id", FIXTURE.regionAttr()));
		fieldPermission.setFieldPermissions(List.of(airport, plant));
		Map<String, Object> visible = QueryPermissions.visibleRule(
				model, fieldPermission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
		JSONObject maskedResult = execute(adapter(visible), visible, """
				{
				  "problem":"Facilities with branch field permissions",
				  "answer":{"steps":[{
				    "graph":{"patterns":[{"objects":[
				      {"idx":0,"variable":"facility","class":"Facility"}
				    ]}]},
				    "output":{"to_user":true,
				      "fields":[
				        {"variable":"facility","field":"__ontomato_class","as":"class"},
				        {"variable":"facility","field":"name","as":"name"},
				        {"variable":"facility","field":"region","as":"region"}
				      ],
				      "sort":{"fields":[{"variable":"facility","field":"__ontomato_class","order":"asc"}]}
				    }
				  }]}
				}
				""", fieldPermission);
		JSONObject airportRow = answer(maskedResult).stream().map(JSONObject::from)
				.filter(row -> FIXTURE.airportClass().equals(row.getString("class")))
				.findFirst().orElseThrow();
		JSONObject plantRow = answer(maskedResult).stream().map(JSONObject::from)
				.filter(row -> FIXTURE.plantClass().equals(row.getString("class")))
				.findFirst().orElseThrow();
		assertEquals("Alpha", airportRow.getString("name"));
		assertEquals("west", plantRow.getString("region"));
		assertNull(plantRow.get("name"));
	}

	@Test
	void interfaceRelationshipExecutesWhenServerSupportsGeneralJoins() throws Exception {
		assumeTrue(serverVersionAtLeast(3, 4, 3),
				"TDengine Interface relationship joins require general join support (3.4.3+)");
		Map<String, Object> model = FIXTURE.model();
		JSONObject graph = execute(adapter(model), model, """
				{
				  "problem":"Facilities and alerts",
				  "answer":{"steps":[{
				    "graph":{"patterns":[{
				      "objects":[
				        {"idx":0,"variable":"facility","class":"Facility"},
				        {"idx":1,"variable":"alert","class":"%s"}
				      ],
				      "relationship":[
				        {"from":0,"to":1,"type":["facility_has_alert"],"min_hops":1,"max_hops":1}
				      ]
				    }]},
				    "output":{"to_user":true,
				      "fields":[
				        {"variable":"facility","field":"__ontomato_class","as":"class"},
				        {"variable":"facility","field":"name","as":"facility_name"},
				        {"variable":"alert","field":"id","as":"alert_id"},
				        {"variable":"alert","field":"severity","as":"severity"}
				      ],
				      "sort":{"fields":[{"variable":"facility","field":"__ontomato_class","order":"asc"}]}
				    }
				  }]}
				}
				""".formatted(FIXTURE.alertClass()), permission());
		com.alibaba.fastjson2.JSONArray rows = answer(graph);
		assertEquals(2, rows.size(), rows.toJSONString());
		assertTrue(rows.stream().allMatch(
				value -> "al_high".equals(JSONObject.from(value).getString("alert_id"))));
	}

	private static boolean serverVersionAtLeast(int major, int minor, int patch) throws Exception {
		try (Connection connection = DriverManager.getConnection(databaseUrl, USER, PASSWORD);
				Statement statement = connection.createStatement();
				ResultSet version = statement.executeQuery("select server_version()")) {
			version.next();
			String[] parts = version.getString(1).split("\\.");
			return Integer.parseInt(parts[0]) > major
					|| (Integer.parseInt(parts[0]) == major && Integer.parseInt(parts[1]) > minor)
					|| (Integer.parseInt(parts[0]) == major && Integer.parseInt(parts[1]) == minor
							&& Integer.parseInt(parts[2]) >= patch);
		}
	}
}
