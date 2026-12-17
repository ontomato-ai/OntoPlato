package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import java.net.URI;
import java.sql.Connection;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterCaller;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamCredential;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.dataAdapter.UpstreamCredentialRequest;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * Verifies that caller-dependent adapters bypass shared statistics/overview caches and concurrent
 * overview single-flight coalescing, propagate explicit context across LiveInstanceGraph's
 * background QUERY_POOL threads, and bind nodes->connections sample tokens to caller + active session.
 */
class LiveInstanceGraphCallerIsolationTest {

	private static final String DOMAIN = "domain-caller-iso";

	private static UserDataPermission fullPermission() {
		UserDataPermission permission = new UserDataPermission();
		permission.setFullData(true);
		return permission;
	}

	private static AdapterQueryContext callerContext(
			String userId, String loginCode, String sessionToken, String upstreamToken, AtomicBoolean sessionActive) {
		DataAdapterExecutionContext base = DataAdapterExecutionContext.of(
				DOMAIN,
				InvocationKind.INTERACTIVE_USER,
				new DataAdapterCaller(DOMAIN, userId, loginCode),
				null);
		return new AdapterQueryContext(
				base,
				"partner-api",
				(type, req) -> sessionActive.get()
						? Optional.of(new DataAdapterUpstreamCredential("partner-sso", req.target(), upstreamToken, null))
						: Optional.empty(),
				sessionToken,
				sessionActive::get);
	}

	private static class CallerSensitiveAdapter implements DataAdapter {
		final AtomicInteger calls = new AtomicInteger();
		final CountDownLatch enteredFirst = new CountDownLatch(1);
		final CountDownLatch releaseFirst = new CountDownLatch(1);
		final boolean blockFirstSummaryCall;

		CallerSensitiveAdapter(boolean blockFirstSummaryCall) {
			this.blockFirstSummaryCall = blockFirstSummaryCall;
		}

		@Override
		public Optional<UpstreamCredentialRequest> upstreamCredentialRequest() {
			return Optional.of(new UpstreamCredentialRequest(
					"partner-ontology", URI.create("https://ontology.partner.example/api/query")));
		}

		@Override
		public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) {
			throw new AssertionError("Expected context-aware executeDsl");
		}

		@Override
		public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls,
				DataAdapterExecutionContext context) throws Exception {
			int n = calls.incrementAndGet();
			if (blockFirstSummaryCall && n == 1) {
				enteredFirst.countDown();
				releaseFirst.await(5, TimeUnit.SECONDS);
			}
			String token = context.upstreamCredential()
					.map(DataAdapterUpstreamCredential::token)
					.orElseThrow(() -> DataAdapterUpstreamAuthException.credentialRequired("partner-ontology"));
			JSONObject step = JSON.parseArray(queryJson).getJSONObject(0)
					.getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
			JSONObject pattern = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0);
			JSONObject firstField = step.getJSONObject("output").getJSONArray("fields").getJSONObject(0);
			if (pattern.containsKey("relationship")) {
				return JSONArray.of(JSONObject.of("answer", JSONArray.of(
						JSONObject.of("source", token + "-1", "target", token + "-2")))).toJSONString();
			}
			if ("count".equals(firstField.getString("function"))) {
				long count = "tok-alice".equals(token) ? 10L : 3L;
				return JSONArray.of(JSONObject.of("answer", JSONArray.of(JSONObject.of("cnt", count)))).toJSONString();
			}
			return JSONArray.of(JSONObject.of("answer", JSONArray.of(
					JSONObject.of("pk", token + "-1", "name", "Node-" + token)))).toJSONString();
		}

		@Override public Connection openConnection() { return null; }
		@Override public String getSampleDataFileName(String d, String c) { return ""; }
		@Override public String querySampleDataByClassName(String c, List<String> a) { return "[]"; }
		@Override public void validatePrimaryKeyName(String a) {}
		@Override public void createNamespace(String n) {}
		@Override public void truncateNamespace(String n) {}
		@Override public void dropNamespace(String n) {}
		@Override public void createClass(String n, Map<String, Object> c) {}
		@Override public void createEdgeType(String n, String e) {}
		@Override public void insertObjects(String n, Map<String, Object> c, JSONArray o) {}
		@Override public void updateObjects(String n, Map<String, Object> c, JSONObject s, JSONObject w) {}
		@Override public void deleteObjects(String n, Map<String, Object> c, JSONObject w) {}
		@Override public void createEdge(String n, String r, String sc, String sid, String tc, String tid) {}
		@Override public void deleteEdge(String n, String r, String sc, String sid, String tc, String tid) {}
		@Override public Map<String, Object> query(JSONObject d, String s, String dm, VectorResourceDao v, DataRagConfig c) { return Map.of(); }
		@Override public JSONArray queryVectorAttr(Map<String, Object> c, String a, String o) { return new JSONArray(); }
		@Override public String sandboxClassName(String n, String c) { return c; }
		@Override public String sandboxObjectId(String n, String o) { return o; }
	}

	@Test
	void callerDependentAdapterNeverSharesCachesOrCoalescesAcrossCallersAndIsolatesSampleTokens() throws Exception {
		AdminService admin = mock(AdminService.class);
		BusinessConfigService configs = mock(BusinessConfigService.class);
		DataAdapterRegistry adapters = mock(DataAdapterRegistry.class);
		BusinessConfig config = new BusinessConfig();
		config.setDataAdapter("partner-api");
		when(configs.get(DOMAIN)).thenReturn(config);
		// Two classes so LiveInstanceGraph fans out onto QUERY_POOL parallel worker threads.
		when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
				{"classDef":[
				  {"className":"Order","attrs":[{"name":"id","primaryKey":true},{"name":"name","bizzkey":true}]},
				  {"className":"Customer","attrs":[{"name":"id","primaryKey":true},{"name":"name","bizzkey":true}]}],
				 "relationship_rule":{"placed_by":{"fromclass":"Order","toclass":"Customer","fromField":"cid","toField":"id"}}}
				"""));
		CallerSensitiveAdapter adapter = new CallerSensitiveAdapter(false);
		when(adapters.create(any(), any())).thenReturn(adapter);

		LiveInstanceGraph graph = new LiveInstanceGraph(admin, configs, adapters);
		UserDataPermission identicalPermission = fullPermission();
		AtomicBoolean aliceActive = new AtomicBoolean(true);
		AtomicBoolean bobActive = new AtomicBoolean(true);
		AdapterQueryContext aliceCtx = callerContext("u-alice", "alice", "sess-alice", "tok-alice", aliceActive);
		AdapterQueryContext bobCtx = callerContext("u-bob", "bob", "sess-bob", "tok-bob", bobActive);

		// 1. Statistics across parallel QUERY_POOL workers must isolate Alice (10+10=20) vs Bob (3+3=6).
		JSONObject aliceStats = graph.query("statistics", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceCtx);
		JSONObject bobStats = graph.query("statistics", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, bobCtx);
		assertEquals(20L, aliceStats.getJSONObject("data").getLongValue("nodeCount"));
		assertEquals(6L, bobStats.getJSONObject("data").getLongValue("nodeCount"));

		// 2. Nodes -> connections sampleToken is bound to caller + session + active status.
		JSONObject aliceNodes = graph.query("nodes", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceCtx);
		JSONObject bobNodes = graph.query("nodes", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, bobCtx);
		assertEquals("tok-alice-1", aliceNodes.getJSONObject("data").getJSONArray("overviewNodes").getJSONObject(0).getString("primaryKey"));
		assertEquals("tok-bob-1", bobNodes.getJSONObject("data").getJSONArray("overviewNodes").getJSONObject(0).getString("primaryKey"));

		String aliceSampleToken = aliceNodes.getJSONObject("data").getString("sampleToken");
		assertNotNull(aliceSampleToken);

		// Alice can load connections using her own sampleToken while active.
		JSONObject aliceConns = graph.query(
				"connections", JSONObject.of("sampleToken", aliceSampleToken),
				identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceCtx);
		assertTrue(aliceConns.getBooleanValue("success"));

		// Bob cannot reuse Alice's sampleToken even with identical platform permissions.
		JSONObject bobReusingAlice = graph.query(
				"connections", JSONObject.of("sampleToken", aliceSampleToken),
				identicalPermission, DOMAIN, ExecutionTarget.LIVE, bobCtx);
		assertFalse(bobReusingAlice.getBooleanValue("success"));
		assertEquals("GRAPH_SAMPLE_EXPIRED", bobReusingAlice.getString("code"));

		// Alice on a different login session cannot reuse the first session's sampleToken.
		AdapterQueryContext aliceSecondSession = callerContext("u-alice", "alice", "sess-alice-2", "tok-alice", aliceActive);
		JSONObject aliceOtherSession = graph.query(
				"connections", JSONObject.of("sampleToken", aliceSampleToken),
				identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceSecondSession);
		assertFalse(aliceOtherSession.getBooleanValue("success"));
		assertEquals("GRAPH_SAMPLE_EXPIRED", aliceOtherSession.getString("code"));

		// After Alice logs out, her own sampleToken is rejected immediately.
		aliceActive.set(false);
		JSONObject aliceAfterLogout = graph.query(
				"connections", JSONObject.of("sampleToken", aliceSampleToken),
				identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceCtx);
		assertFalse(aliceAfterLogout.getBooleanValue("success"));
		assertEquals("GRAPH_SAMPLE_EXPIRED", aliceAfterLogout.getString("code"));
	}

	@Test
	void concurrentSummaryQueriesForDifferentCallersDoNotCoalesceSingleFlight() throws Exception {
		AdminService admin = mock(AdminService.class);
		BusinessConfigService configs = mock(BusinessConfigService.class);
		DataAdapterRegistry adapters = mock(DataAdapterRegistry.class);
		BusinessConfig config = new BusinessConfig();
		config.setDataAdapter("partner-api");
		when(configs.get(DOMAIN)).thenReturn(config);
		when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
				{"classDef":[{"className":"Order","attrs":[{"name":"id","primaryKey":true},{"name":"name","bizzkey":true}]}],
				 "relationship_rule":{}}
				"""));
		CallerSensitiveAdapter adapter = new CallerSensitiveAdapter(true);
		when(adapters.create(any(), any())).thenReturn(adapter);

		LiveInstanceGraph graph = new LiveInstanceGraph(admin, configs, adapters);
		UserDataPermission identicalPermission = fullPermission();
		AtomicBoolean active = new AtomicBoolean(true);
		AdapterQueryContext aliceCtx = callerContext("u-alice", "alice", "sess-alice", "tok-alice", active);
		AdapterQueryContext bobCtx = callerContext("u-bob", "bob", "sess-bob", "tok-bob", active);

		ExecutorService exec = Executors.newFixedThreadPool(2);
		try {
			Future<JSONObject> aliceFuture = exec.submit(
					() -> graph.query("summary", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, aliceCtx));
			assertTrue(adapter.enteredFirst.await(5, TimeUnit.SECONDS));

			// While Alice's summary query is in flight, Bob's concurrent summary query runs independently
			// and finishes without waiting for or receiving Alice's cached result.
			JSONObject bobSummary = graph.query("summary", new JSONObject(), identicalPermission, DOMAIN, ExecutionTarget.LIVE, bobCtx);
			assertEquals(3L, bobSummary.getJSONObject("data").getLongValue("nodeCount"));
			assertEquals("tok-bob-1", bobSummary.getJSONObject("data").getJSONArray("overviewNodes").getJSONObject(0).getString("primaryKey"));

			adapter.releaseFirst.countDown();
			JSONObject aliceSummary = aliceFuture.get(5, TimeUnit.SECONDS);
			assertEquals(10L, aliceSummary.getJSONObject("data").getLongValue("nodeCount"));
			assertEquals("tok-alice-1", aliceSummary.getJSONObject("data").getJSONArray("overviewNodes").getJSONObject(0).getString("primaryKey"));
		} finally {
			exec.shutdownNow();
		}
	}

	@Test
	void classifyClassFailurePreservesStructuredUpstreamAuthReasons() {
		LiveInstanceGraph.ClassFailure expired = LiveInstanceGraph.classifyClassFailure(
				DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology"));
		assertEquals("unavailable", expired.status());
		assertEquals("UPSTREAM_CREDENTIAL_EXPIRED", expired.reasonCode());

		LiveInstanceGraph.ClassFailure denied = LiveInstanceGraph.classifyClassFailure(
				DataAdapterUpstreamAuthException.accessDenied("partner-ontology"));
		assertEquals("refused", denied.status());
		assertEquals("UPSTREAM_ACCESS_DENIED", denied.reasonCode());

		LiveInstanceGraph.ClassFailure unavailable = LiveInstanceGraph.classifyClassFailure(
				DataAdapterUpstreamAuthException.serviceUnavailable("partner-ontology", null));
		assertEquals("unavailable", unavailable.status());
		assertEquals("UPSTREAM_SERVICE_UNAVAILABLE", unavailable.reasonCode());
	}
}
