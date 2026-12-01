package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.sun.net.httpserver.HttpServer;

import io.ontomato.dataengine.config.DataRagConfig;

/** Design 5: M3 is reached through the domain's own saved connection, never through global configuration. */
class M3AdapterConnectionTest {

	private final M3AdapterProvider provider = new M3AdapterProvider();
	private final List<HttpServer> servers = new ArrayList<>();

	@AfterEach
	void stop() {
		servers.forEach(server -> server.stop(0));
	}

	@Test
	void sandboxUsesAShortNamespaceAndProbesAnEmptyClass() throws Exception {
		var fake = serve("{\"status\":\"ok\",\"message\":[]}");
		var connection = new DataAdapterConnection();
		connection.put("url", "127.0.0.1:" + fake.port);
		var adapter = new M3Adapter(connection, List.of());
		String logical = "/customer/期中检查材料提交记录复核归档表";
		var target = new SandboxTarget("sandbox", "dep001", "abcdefgh",
				Map.of(logical, "ot_sb_dep001_abcdefgh_c01"), Map.of(), Map.of());
		adapter.forSandbox(target);
		assertEquals("/ot_sb_dep001_abcdefgh/c01", adapter.sandboxClassName(target.namespace(), logical));
		assertEquals("ot_sb_dep001_abcdefgh_42", adapter.sandboxObjectId(target.namespace(), "42"));
		assertEquals("passed", adapter.probeSandboxPermission("dep001").status());
		assertTrue(fake.requests.get(0).body().contains("ot_sb_dep001_p_"));
		assertTrue(fake.requests.get(1).body().contains("ot_sb_dep001_p_"));
	}

	@Test
	void sandboxWritesResolveQualifiedOntologyClassesAndRecordOnlyNativeResources() throws Exception {
		var m3 = serve("{\"status\":\"ok\",\"message\":[]}");
		String order = "/biz/Order", item = "/biz/Item";
		var target = new SandboxTarget("sandbox", "dep001", "abcdefgh",
				Map.of(order, "ot_sb_dep001_abcdefgh_c01", item, "ot_sb_dep001_abcdefgh_c02"),
				Map.of("items", "ot_sb_dep001_abcdefgh_r01"), Map.of());
		var adapter = adapter(m3, "demo", "admin", "pw").forSandbox(target);
		var orderDef = JSONObject.of("className", order, "attrs", List.of(
				JSONObject.of("name", "id", "type", "varchar", "primaryKey", true),
				JSONObject.of("name", "description", "type", "text")));
		String namespace = target.namespace();
		var where = JSONObject.of("field", "id", "operator", "=", "value", "order-1");

		adapter.insertObjects(namespace, orderDef, JSONArray.of(JSONObject.of("id", "order-1")));
		adapter.updateObjects(namespace, orderDef, JSONObject.of("description", "updated"), where);
		adapter.deleteObjects(namespace, orderDef, where);
		adapter.createEdge(namespace, "items", order, "order-1", item, "item-1");
		adapter.deleteEdge(namespace, "items", order, "order-1", item, "item-1");

		String physical = "/ot_sb_dep001_abcdefgh/c01";
		String id = "ot_sb_dep001_abcdefgh_order-1";
		List<JSONObject> requests = m3.requests.stream().map(request -> JSON.parseObject(request.body())).toList();
		assertEquals(List.of(
				"insert into " + physical + "(id,description) values(?,?)",
				"update " + physical + " set description = ? where id = '" + id + "'",
				"delete from " + physical + " where id = '" + id + "'",
				"update " + physical + " set items = items + ? where id = ?",
				"update " + physical + " set items = items - ? where id = ?"),
				requests.stream().map(request -> request.getString("mql")).toList());
		assertEquals(id, requests.getFirst().getJSONArray("values").getJSONArray(0).getString(0));
		var edgeIds = JSONArray.of("ot_sb_dep001_abcdefgh_item-1", id);
		assertEquals(edgeIds, requests.get(3).getJSONArray("values").getJSONArray(0));
		assertEquals(edgeIds, requests.get(4).getJSONArray("values").getJSONArray(0));
		assertEquals(JSONObject.of("kind", "namespace-member", "name", physical),
				adapter.sandboxClassArtifact(namespace, order));
		assertNull(adapter.sandboxEdgeArtifact("items"));
	}

	@Test
	void sandboxQueryMapsObjectIdsInsideANegatedCondition() throws Exception {
		var m3 = serve("{\"status\":\"ok\",\"message\":[{\"answer\":[]}]}");
		String order = "/biz/Order";
		var target = new SandboxTarget("sandbox", "dep001", "abcdefgh",
				Map.of(order, "ot_sb_dep001_abcdefgh_c01"), Map.of(), Map.of());
		var connection = new DataAdapterConnection();
		connection.put("url", "127.0.0.1:" + m3.port);
		var orderDef = JSONObject.of("className", order, "attrs", List.of(
				JSONObject.of("name", "id", "type", "varchar", "primaryKey", true)));
		var adapter = new M3Adapter(connection, List.of(orderDef)).forSandbox(target);
		var config = new DataRagConfig();
		config.setDslMightTimeFormats(new String[0]);

		adapter.query(JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"n","class":"/biz/Order",
				  "conditions":{"properties":{"operator":"logic","not":[{"field":"id","operator":"=","value":"order-1"}]}}}]}]},
				  "output":{"fields":[{"variable":"n","field":"id","as":"id"}],"to_user":true}}]}}
				"""), target.sandboxId(), "business", null, config);

		var object = step(sent(m3.only())).getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0);
		assertEquals("/ot_sb_dep001_abcdefgh/c01", object.getString("class"));
		assertEquals("ot_sb_dep001_abcdefgh_order-1", object.getJSONObject("conditions")
				.getJSONObject("properties").getJSONArray("not").getJSONObject(0).getString("value"));
	}

	@Test
	void declaresTheFourContractFields() {
		assertTrue(provider.connectionFields().containsAll(List.of("url", "company", "user", "password")),
				provider.connectionFields().toString());
	}

	@Test
	void aConnectionTestRunsOneMqlOnTheGivenServerWithItsBasicCredential() throws Exception {
		Recorder m3 = serve("{\"status\":\"ok\",\"message\":[{\"name\":\"/ns/pump\"}]}");

		JSONObject report = adapter(m3, "demo", "admin", "p:w").testConnection();

		Request request = m3.only();
		assertEquals("/mxobject/mql", request.path());
		assertEquals(basic("demo.admin:p:w"), request.authorization());
		assertEquals("mql=select name from /system/class", URLDecoder.decode(request.body(), StandardCharsets.UTF_8));
		assertEquals(JSONArray.of(JSONObject.of("name", "/ns/pump", "type", "TABLE")), report.getJSONArray("tables"));
	}

	@Test
	void aFailedStatusFailsTheConnectionTestWithM3sMessage() throws Exception {
		Recorder m3 = serve("{\"status\":\"error\",\"message\":\"bad credential\"}");

		Exception failure = assertThrows(Exception.class, () -> adapter(m3, "demo", "admin", "wrong").testConnection());

		assertEquals("bad credential", failure.getMessage());
	}

	@Test
	void aDslReachesTheDataScriptOfTheGivenServerWithTheDefaultRowLimit() throws Exception {
		Recorder m3 = serve("{\"status\":\"ok\",\"message\":\"[{\\\"answer\\\":[]}]\"}");
		String dsl = "[{\"problem\":\"\",\"answer\":{\"steps\":[{\"graph\":{\"patterns\":[{\"objects\":"
				+ "[{\"idx\":0,\"variable\":\"n\",\"class\":\"/ns/pump\"}]}],\"pattern_logic\":\"and\"},"
				+ "\"output\":{\"to_user\":true,\"fields\":[{\"variable\":\"n\",\"field\":\"id\",\"as\":\"pk\"}]}}]}}]";

		assertEquals("[{\"answer\":[]}]", adapter(m3, "demo", "admin", "pw").executeDsl(dsl, "s1", DslExecutionMode.RAW, new ArrayList<>()));

		Request request = m3.only();
		assertEquals("/script/exec/js", request.path());
		assertTrue(request.query().contains("filepath=/matrix/uino/aisearch.js"), request.query());
		assertTrue(request.query().contains("issys=true"), request.query());
		assertEquals(basic("demo.admin:pw"), request.authorization());
		// The instance graph's pattern DSL reaches M3 as written, no namespace is sent, and a query without its own
		// limit asks for one row beyond the engine's default cap.
		JSONArray expected = JSON.parseArray(dsl);
		step(expected).getJSONObject("output").put("limit",
				JSONObject.of("count", DslRowLimit.defaultRowLimit() + 1, "offset", 0));
		assertEquals(expected, sent(request));
	}

	@Test
	void arrayAndEncodedAnswersPreserveNullColumnsForSourceAnalysis() throws Exception {
		String answer = "[{\"answer\":[{\"pk\":null}]}]";
		String dsl = "[{\"problem\":\"\",\"answer\":{\"steps\":[{\"graph\":{\"patterns\":[{\"objects\":"
				+ "[{\"idx\":0,\"variable\":\"n\",\"class\":\"/ns/pump\"}]}],\"pattern_logic\":\"and\"},"
				+ "\"output\":{\"to_user\":true,\"fields\":[{\"variable\":\"n\",\"field\":\"id\",\"as\":\"pk\"}]}}]}}]";
		for (Object message : List.of(JSON.parseArray(answer), answer)) {
			Recorder m3 = serve(JSON.toJSONString(JSONObject.of("status", "ok", "message", message),
					com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue));
			String result = adapter(m3, "demo", "admin", "pw")
					.executeDsl(dsl, "s1", DslExecutionMode.RAW, new ArrayList<>());
			JSONObject row = JSON.parseArray(result).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
			assertTrue(row.containsKey("pk"), "Null output columns must survive adapter serialization");
			assertEquals(null, row.get("pk"));
		}
	}

	@Test
	void oneQueryIsSentWithItsLikeLiteralTheDefaultLimitAndASingleHopAndIsMarkedWhenCapped() throws Exception {
		Recorder m3 = serve("{\"status\":\"ok\",\"message\":\"[{\\\"answer\\\":[1,2,3]}]\"}");
		String previous = System.setProperty("ontomato.dsl.defaultRowLimit", "2");
		try {
			String result = adapter(m3, "demo", "admin", "pw").executeDsl(graphDsl(
					"{'operator':'logic','and':[{'field':'name','operator':'like','value':'%张\\\\三%','escape':'\\\\'},"
							+ "{'operator':'logic','not':[{'field':'size','operator':'=','value':'3'}]}]}", -1),
					"s1", DslExecutionMode.RAW, new ArrayList<>());

			JSONObject step = step(sent(m3.only()));
			JSONObject pattern = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0);
			JSONObject like = pattern.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions")
					.getJSONObject("properties").getJSONArray("and").getJSONObject(0);
			// The parameter's escaped character goes out as plain text, without an escape key aisearch.js may misread.
			assertEquals("%张三%", like.getString("value"));
			assertTrue(!like.containsKey("escape"), like.toJSONString());
			assertEquals(JSONObject.of("count", 3, "offset", 0), step.getJSONObject("output").getJSONObject("limit"));
			JSONObject relationship = pattern.getJSONArray("relationships").getJSONObject(0);
			assertEquals(1, relationship.getIntValue("min_hops"));
			assertEquals(1, relationship.getIntValue("max_hops"));
			// The probe row is dropped and the capped answer says so.
			JSONObject answer = JSON.parseArray(result).getJSONObject(0);
			assertEquals(JSONArray.of(1, 2), answer.getJSONArray("answer"));
			assertEquals(true, answer.getBoolean(DslRowLimit.TRUNCATED));
			assertEquals(2, answer.getIntValue(DslRowLimit.ROW_LIMIT));
		} finally {
			if (previous == null) System.clearProperty("ontomato.dsl.defaultRowLimit");
			else System.setProperty("ontomato.dsl.defaultRowLimit", previous);
		}
	}

	@Test
	void aShapeM3CannotHonorIsRefusedBeforeAnythingIsSent() throws Exception {
		Recorder m3 = serve("{\"status\":\"ok\",\"message\":\"[{\\\"answer\\\":[]}]\"}");
		DataAdapter adapter = adapter(m3, "demo", "admin", "pw");
		Map<String, DslContractViolationException.Code> refused = Map.of(
				// An escaped wildcard in a parameter value would otherwise widen the match.
				graphDsl("{'operator':'logic','and':[{'field':'name','operator':'like','value':'%\\\\%%','escape':'\\\\'}]}", 1),
				DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				graphDsl("{'operator':'logic','and':[{'field':'name','operator':'=','value':'a'}]}", 3),
				DslContractViolationException.Code.UNSUPPORTED_JOIN_ARITY,
				graphDsl("{'operator':'logic','and':[{'field':'name','operator':'regexp','value':'a'}]}", 1),
				DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE);
		for (Map.Entry<String, DslContractViolationException.Code> shape : refused.entrySet()) {
			DslContractViolationException error = assertThrows(DslContractViolationException.class,
					() -> adapter.executeDsl(shape.getKey(), "s1", DslExecutionMode.RAW, new ArrayList<>()), shape.getKey());
			assertEquals(shape.getValue(), error.getViolations().get(0).getCode(), shape.getKey());
		}
		assertEquals(List.of(), m3.requests);
	}

	/** One graph question over pumps related to sites, with the given pump conditions and relationship hops. */
	private static String graphDsl(String properties, int maxHops) {
		return ("[{'problem':'','answer':{'steps':[{'graph':{'patterns':[{'objects':[{'idx':0,'variable':'p','class':'/ns/pump',"
				+ "'conditions':{'properties':" + properties + "}},{'idx':1,'variable':'s','class':'/ns/site'}],"
				+ "'relationships':[{'type':['located_at'],'from':'p','to':'s','min_hops':1,'max_hops':" + maxHops + "}]}],"
				+ "'pattern_logic':'and'},'output':{'to_user':true,'fields':[{'variable':'p','field':'id','as':'pk'}]}}]}}]")
				.replace('\'', '"');
	}

	private static JSONArray sent(Request request) {
		String input = URLDecoder.decode(request.body(), StandardCharsets.UTF_8).substring("input=".length());
		return JSON.parseArray(JSON.parseObject(input).getString("queryjson"));
	}

	private static JSONObject step(JSONArray dsl) {
		return dsl.getJSONObject(0).getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
	}

	@Test
	void twoDomainsReachTheirOwnServers() throws Exception {
		Recorder first = serve("{\"status\":\"ok\",\"message\":[]}");
		Recorder second = serve("{\"status\":\"ok\",\"message\":[]}");

		adapter(first, "a", "u1", "p1").testConnection();
		adapter(second, "b", "u2", "p2").testConnection();

		assertEquals(basic("a.u1:p1"), first.only().authorization());
		assertEquals(basic("b.u2:p2"), second.only().authorization());
	}

	@Test
	void aWriteIsJsonWithItsValues() throws Exception {
		Recorder m3 = serve("{\"status\":\"ok\"}");
		Map<String, Object> pump = Map.of("className", "/ns/pump",
				"attrs", List.of(Map.of("name", "id", "type", "varchar"), Map.of("name", "size", "type", "int")));

		adapter(m3, "demo", "admin", "pw").insertObjects(null, pump, JSONArray.of(JSONObject.of("id", "P1", "size", 3)));

		Request request = m3.only();
		assertEquals("/mxobject/mql", request.path());
		assertTrue(request.contentType().startsWith("application/json"), request.contentType());
		assertEquals(basic("demo.admin:pw"), request.authorization());
		JSONObject body = JSON.parseObject(request.body());
		assertTrue(body.get("mql") instanceof String);
		assertTrue(body.get("values") instanceof JSONArray);
	}

	@Test
	void onlyIdCanKeyAnM3Class() throws Exception {
		// Design 3: M3 keys objects by id; the rule lives in the M3 adapter, not in the core.
		DataAdapter adapter = provider.create(new DataAdapterConnection(), new DataRagConfig(), null);
		adapter.validatePrimaryKeyName("id");
		assertThrows(Exception.class, () -> adapter.validatePrimaryKeyName("code"));
	}

	private DataAdapter adapter(Recorder server, String company, String user, String password) {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", "127.0.0.1:" + server.port);
		connection.put("company", company);
		connection.put("user", user);
		connection.put("password", password);
		return provider.create(connection, new DataRagConfig(), Map.of("classDef", List.of()));
	}

	private static String basic(String credential) {
		return "Basic " + Base64.getEncoder().encodeToString(credential.getBytes(StandardCharsets.UTF_8));
	}

	private record Request(String path, String query, String authorization, String contentType, String body) {
	}

	private static final class Recorder {
		final List<Request> requests = new ArrayList<>();
		int port;

		Request only() {
			assertEquals(1, requests.size(), requests.toString());
			return requests.get(0);
		}
	}

	/** A local stand-in for one M3 server that answers every request with {@code response}. */
	private Recorder serve(String response) throws Exception {
		Recorder recorder = new Recorder();
		HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
		server.createContext("/", exchange -> {
			String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
			recorder.requests.add(new Request(exchange.getRequestURI().getPath(), exchange.getRequestURI().getRawQuery(),
					exchange.getRequestHeaders().getFirst("Authorization"), exchange.getRequestHeaders().getFirst("Content-Type"), body));
			byte[] bytes = response.getBytes(StandardCharsets.UTF_8);
			exchange.getResponseHeaders().add("Content-Type", "application/json");
			exchange.sendResponseHeaders(200, bytes.length);
			exchange.getResponseBody().write(bytes);
			exchange.close();
		});
		server.start();
		servers.add(server);
		recorder.port = server.getAddress().getPort();
		return recorder;
	}
}
