package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import java.net.URI;
import java.sql.Connection;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException.Reason;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.UpstreamCredentialTarget;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.identityplugin.UpstreamCredentialStore;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.util.ErrorText;

/**
 * Verifies end-to-end leaf credential isolation across MultiDataSourceAdapter and
 * EpistemeRoutingAdapter, non-interactive caller semantics, legacy v1 DataAdapter compatibility,
 * and non-401 upstream error classification.
 */
class DataAdapterCallerContextTest {

	private static final String DOMAIN = "domain-1";
	private static final URI PARTNER_URI = URI.create("https://ontology.partner.example/api/v1/query");

	private static class PartnerStubAdapter implements DataAdapter {
		final String sourceLabel;
		final Optional<UpstreamCredentialRequest> request;
		final boolean requireUserCredential;
		final List<DataAdapterExecutionContext> observed = new ArrayList<>();

		PartnerStubAdapter(String sourceLabel, Optional<UpstreamCredentialRequest> request, boolean requireUserCredential) {
			this.sourceLabel = sourceLabel;
			this.request = request;
			this.requireUserCredential = requireUserCredential;
		}

		@Override
		public Optional<UpstreamCredentialRequest> upstreamCredentialRequest() {
			return request;
		}

		@Override
		public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) {
			throw new AssertionError("Expected 5-arg executeDsl with context");
		}

		@Override
		public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls,
				DataAdapterExecutionContext context) {
			observed.add(context);
			if (requireUserCredential && context.upstreamCredential().isEmpty()) {
				throw DataAdapterUpstreamAuthException.credentialRequired(request.map(UpstreamCredentialRequest::target).orElse(null));
			}
			String tokenSeen = context.upstreamCredential().map(DataAdapterUpstreamCredential::token).orElse("none");
			String callerCode = context.caller().map(DataAdapterCaller::loginCode).orElse("system");
			return JSONArray.of(JSONObject.of("answer", JSONArray.of(JSONObject.of(
					"source", sourceLabel,
					"caller", callerCode,
					"kind", context.invocationKind().name(),
					"token", tokenSeen)))).toJSONString();
		}

		@Override public Connection openConnection() { return null; }
		@Override public String getSampleDataFileName(String dir, String cls) { return dir + "/" + cls; }
		@Override public String querySampleDataByClassName(String cls, List<String> attrs) { return "[]"; }
		@Override public void validatePrimaryKeyName(String attrName) {}
		@Override public void createNamespace(String namespace) {}
		@Override public void truncateNamespace(String namespace) {}
		@Override public void dropNamespace(String namespace) {}
		@Override public void createClass(String namespace, Map<String, Object> classDef) {}
		@Override public void createEdgeType(String namespace, String edgeName) {}
		@Override public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) {}
		@Override public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) {}
		@Override public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) {}
		@Override public void createEdge(String ns, String rel, String sc, String sid, String tc, String tid) {}
		@Override public void deleteEdge(String ns, String rel, String sc, String sid, String tc, String tid) {}
		@Override public Map<String, Object> query(JSONObject dsl, String s, String d, VectorResourceDao v, DataRagConfig c) { return Map.of(); }
		@Override public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) { return new JSONArray(); }
		@Override public String sandboxClassName(String namespace, String className) { return className; }
		@Override public String sandboxObjectId(String namespace, String objectId) { return objectId; }
	}

	private static DataAdapterProvider stubProvider(String type, DataAdapter instance) {
		return new DataAdapterProvider() {
			@Override public String type() { return type; }
			@Override public String label() { return type; }
			@Override public boolean requiresJoinFields() { return true; }
			@Override public List<String> connectionFields() { return List.of(); }
			@Override public Map<String, String> connectionExamples() { return Map.of(); }
			@Override public DataAdapter create(DataAdapterConnection c, DataRagConfig r, Map<String, Object> rule) {
				return instance;
			}
		};
	}

	private static String dslFor(String className) {
		JSONObject obj = JSONObject.of("idx", 0, "variable", "v", "class", className);
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(obj)))),
				"output", JSONObject.of("to_user", true, "fields", JSONArray.of(JSONObject.of("variable", "v", "field", "id", "as", "id"))));
		return JSONArray.of(JSONObject.of("problem", "", "answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	private static UserDetail user(String id, String loginCode, String domainId) {
		UserDetail detail = new UserDetail();
		detail.setId(id);
		detail.setLoginCode(loginCode);
		detail.setUserName(loginCode);
		detail.setDomainId(domainId);
		detail.setEnable(true);
		return detail;
	}

	@Test
	void multiSourceAndEpistemeRoutingDeliverSingleCredentialOnlyToAuthorizedLeafAndIsolateUsers() throws Exception {
		Instant now = Instant.parse("2026-12-17T09:00:00Z");
		Set<String> activeSessions = ConcurrentHashMap.newKeySet();
		activeSessions.add("sess-alice-1|u-alice|" + DOMAIN);
		activeSessions.add("sess-alice-2|u-alice|" + DOMAIN);
		activeSessions.add("sess-bob|u-bob|" + DOMAIN);

		IdentityPluginConfig plugin = new IdentityPluginConfig(
				"partner-sso", true, 10, Set.of(Capability.REDIRECT),
				Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of(),
				List.of(new UpstreamCredentialTarget(
						"partner-ontology",
						Set.of("partner-api"),
						Set.of("https://ontology.partner.example/api/v1"))));
		IdentityPluginRegistry pluginRegistry = new IdentityPluginRegistry(
				List.of(plugin), null, null, new StandardEnvironment(), "");
		UpstreamCredentialStore store = new UpstreamCredentialStore(
				pluginRegistry, Clock.fixed(now, ZoneOffset.UTC),
				(tk, uid, dom) -> activeSessions.contains(tk + "|" + uid + "|" + dom));

		// Two users + two concurrent sessions for Alice each have distinct upstream tokens.
		store.bindPendingTicket("t-a1", "partner-sso", "u-alice", DOMAIN,
				List.of(new UpstreamCredential("partner-ontology", "alice-device-1-tok", now.plusSeconds(300))), Duration.ofSeconds(60));
		store.activateSessionFromTicket("t-a1", "sess-alice-1", "u-alice", DOMAIN);

		store.bindPendingTicket("t-a2", "partner-sso", "u-alice", DOMAIN,
				List.of(new UpstreamCredential("partner-ontology", "alice-device-2-tok", now.plusSeconds(300))), Duration.ofSeconds(60));
		store.activateSessionFromTicket("t-a2", "sess-alice-2", "u-alice", DOMAIN);

		store.bindPendingTicket("t-b", "partner-sso", "u-bob", DOMAIN,
				List.of(new UpstreamCredential("partner-ontology", "bob-tok", now.plusSeconds(300))), Duration.ofSeconds(60));
		store.activateSessionFromTicket("t-b", "sess-bob", "u-bob", DOMAIN);

		DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
		when(memberships.identity("u-alice", DOMAIN)).thenReturn(user("u-alice", "alice_emp", DOMAIN));
		when(memberships.identity("u-bob", DOMAIN)).thenReturn(user("u-bob", "bob_emp", DOMAIN));
		DataAdapterQueryContexts contexts = new DataAdapterQueryContexts(store, memberships);

		PartnerStubAdapter partnerLeaf = new PartnerStubAdapter(
				"partner", Optional.of(new UpstreamCredentialRequest("partner-ontology", PARTNER_URI)), true);
		// Sibling datasource in the same domain tries to request the same target under another adapterType.
		PartnerStubAdapter siblingLeaf = new PartnerStubAdapter(
				"sibling", Optional.of(new UpstreamCredentialRequest("partner-ontology", PARTNER_URI)), false);
		PartnerStubAdapter epistemePgLeaf = new PartnerStubAdapter("episteme-pg", Optional.empty(), false);

		JdbcProps platformDb = new JdbcProps();
		platformDb.setUrl("jdbc:postgresql://pg:5432/platform");
		platformDb.setUsername("u");
		platformDb.setPassword("p");

		DataRagConfig ragConfig = new DataRagConfig();
		MultiDataSourceAdapterProvider multiProvider = new MultiDataSourceAdapterProvider();
		DataAdapterRegistry adapterRegistry = new DataAdapterRegistry(List.of(
				stubProvider("partner-api", partnerLeaf),
				stubProvider("other-api", siblingLeaf),
				stubProvider("postgresql", epistemePgLeaf),
				multiProvider), ragConfig, platformDb);
		org.springframework.test.util.ReflectionTestUtils.setField(multiProvider, "registry", adapterRegistry);

		BusinessConfig businessConfig = new BusinessConfig();
		businessConfig.setDataAdapter("multi");
		MultiDataSourceDefinition multiDef = new MultiDataSourceDefinition();
		DataSourceEntry partnerSource = new DataSourceEntry();
		partnerSource.setId("src-partner");
		partnerSource.setAdapterType("partner-api");
		DataSourceEntry siblingSource = new DataSourceEntry();
		siblingSource.setId("src-sibling");
		siblingSource.setAdapterType("other-api");
		multiDef.setDataSources(List.of(partnerSource, siblingSource));
		ClassRoute routePartner = new ClassRoute();
		routePartner.setForOntoMap("Order");
		routePartner.setSourceId("src-partner");
		ClassRoute routeSibling = new ClassRoute();
		routeSibling.setForOntoMap("AuditLog");
		routeSibling.setSourceId("src-sibling");
		multiDef.setClasses(List.of(routePartner, routeSibling));
		businessConfig.setMultiDataSource(multiDef);
		BusinessConfig.EpistemeStorage episteme = new BusinessConfig.EpistemeStorage();
		episteme.setSchema("episteme_domain_1");
		businessConfig.setEpisteme(episteme);

		Map<String, Object> rule = new LinkedHashMap<>();
		rule.put("classDef", List.of());
		rule.put("relationship_rule", Map.of());

		EpistemeRoutingAdapter routed = new EpistemeRoutingAdapter(
				adapterRegistry, businessConfig, ragConfig, platformDb, rule);
		assertTrue(routed.resultsDependOnCaller());

		// 1. Alice session 1 vs Alice session 2 vs Bob: each gets its own token on partnerLeaf.
		QueryAccessService.Access alice1 = new QueryAccessService.Access(
				user("u-alice", "alice_emp", DOMAIN), new UserDataPermission(), null, null, null)
				.withOriginSessionToken("sess-alice-1");
		QueryAccessService.Access alice2 = new QueryAccessService.Access(
				user("u-alice", "alice_emp", DOMAIN), new UserDataPermission(), null, null, null)
				.withOriginSessionToken("sess-alice-2");
		QueryAccessService.Access bob = new QueryAccessService.Access(
				user("u-bob", "bob_emp", DOMAIN), new UserDataPermission(), null, null, null)
				.withOriginSessionToken("sess-bob");

		JSONObject resA1 = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("Order"), "s1", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(alice1, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		JSONObject resA2 = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("Order"), "s2", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(alice2, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		JSONObject resBob = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("Order"), "s3", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(bob, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);

		assertEquals("alice-device-1-tok", resA1.getString("token"));
		assertEquals("alice_emp", resA1.getString("caller"));
		assertEquals("INTERACTIVE_USER", resA1.getString("kind"));
		assertEquals("alice-device-2-tok", resA2.getString("token"));
		assertEquals("bob-tok", resBob.getString("token"));
		assertEquals("bob_emp", resBob.getString("caller"));

		// 2. Sibling datasource ("other-api") and Episteme PostgreSQL NEVER receive Alice's token.
		JSONObject resSibling = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("AuditLog"), "s4", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(alice1, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		assertEquals("none", resSibling.getString("token"));
		assertEquals("alice_emp", resSibling.getString("caller"));

		JSONObject resEpisteme = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("episteme_document"), "s5", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(alice1, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		assertEquals("none", resEpisteme.getString("token"));

		// 3. Same-user delegated QueryGrant gets Alice's token; independent execution account does NOT.
		store.bindGrant("jti-alice", "sess-alice-1", "u-alice", DOMAIN, now.plusSeconds(120));
		QueryAccessService.Access delegatedAlice = new QueryAccessService.Access(
				new QueryAccessService.GrantUser("u-alice", DOMAIN), new UserDataPermission(),
				JSONObject.of("jti", "jti-alice", "userId", "u-alice", "domainId", DOMAIN),
				"oq.stub.sig", now.plusSeconds(120).toEpochMilli())
				.withExecution("u-alice", "u-alice");
		JSONObject resDelegated = JSONArray.parseArray(DslAdapterExecution.execute(
				routed, dslFor("Order"), "s6", DslExecutionMode.RAW, new ArrayList<>(),
				contexts.fromAccess(delegatedAlice, "multi"))).getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		assertEquals("alice-device-1-tok", resDelegated.getString("token"));
		assertEquals("alice_emp", resDelegated.getString("caller"));
		assertEquals("DELEGATED_USER", resDelegated.getString("kind"));

		// Independent execution account (Alice initiates, Bob executes): no credential, real execution caller kept.
		QueryAccessService.Access independentExec = new QueryAccessService.Access(
				user("u-bob", "bob_emp", DOMAIN), new UserDataPermission(), null, null, null)
				.withOriginSessionToken("sess-alice-1")
				.withExecution("u-bob", "u-alice");
		assertNull(independentExec.originSessionToken());
		AdapterQueryContext nonInteractiveCtx = contexts.fromAccess(independentExec, "multi");
		assertEquals(InvocationKind.NON_INTERACTIVE_USER, nonInteractiveCtx.baseContext().invocationKind());
		assertEquals("bob_emp", nonInteractiveCtx.baseContext().caller().orElseThrow().loginCode());
		DataAdapterUpstreamAuthException refused = assertThrows(
				DataAdapterUpstreamAuthException.class,
				() -> DslAdapterExecution.execute(
						routed, dslFor("Order"), "s7", DslExecutionMode.RAW, new ArrayList<>(), nonInteractiveCtx));
		assertEquals(Reason.CREDENTIAL_REQUIRED, refused.reason());

		// 4. SYSTEM context (e.g. derived permission attribute lookup) has no caller and no credential.
		AdapterQueryContext systemCtx = contexts.system(DOMAIN, "multi");
		assertEquals(InvocationKind.SYSTEM, systemCtx.baseContext().invocationKind());
		assertTrue(systemCtx.baseContext().caller().isEmpty());
		assertThrows(DataAdapterUpstreamAuthException.class,
				() -> DslAdapterExecution.execute(routed, dslFor("Order"), "s8", DslExecutionMode.RAW, new ArrayList<>(), systemCtx));

		// 5. Direct 5-arg executeDsl on routing adapters strips any unverified pre-resolved credential.
		DataAdapterExecutionContext directWithAliceCred = DataAdapterExecutionContext.of(
				DOMAIN,
				InvocationKind.INTERACTIVE_USER,
				new DataAdapterCaller(DOMAIN, "u-alice", "alice_emp"),
				new DataAdapterUpstreamCredential("partner-ontology", "partner-ontology", "alice-device-1-tok", now.plusSeconds(300)));
		JSONObject directSibling = JSONArray.parseArray(routed.executeDsl(
				dslFor("AuditLog"), "s9", DslExecutionMode.RAW, new ArrayList<>(), directWithAliceCred))
				.getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		assertEquals("none", directSibling.getString("token"));
		DataAdapterUpstreamAuthException directPartnerRefused = assertThrows(
				DataAdapterUpstreamAuthException.class,
				() -> routed.executeDsl(dslFor("Order"), "s10", DslExecutionMode.RAW, new ArrayList<>(), directWithAliceCred));
		assertEquals(Reason.CREDENTIAL_REQUIRED, directPartnerRefused.reason());

		MultiDataSourceAdapter multiDirect = new MultiDataSourceAdapter(adapterRegistry, businessConfig, ragConfig, rule);
		JSONObject multiDirectSibling = JSONArray.parseArray(multiDirect.executeDsl(
				dslFor("AuditLog"), "s11", DslExecutionMode.RAW, new ArrayList<>(), directWithAliceCred))
				.getJSONObject(0).getJSONArray("answer").getJSONObject(0);
		assertEquals("none", multiDirectSibling.getString("token"));
		assertThrows(DataAdapterUpstreamAuthException.class,
				() -> multiDirect.executeDsl(dslFor("Order"), "s12", DslExecutionMode.RAW, new ArrayList<>(), directWithAliceCred));
	}

	@Test
	void fromAccessClassifiesNonInteractiveGrantAndCredentialLessDelegatedGrant() {
		Instant now = Instant.parse("2026-12-17T09:00:00Z");
		Set<String> activeSessions = ConcurrentHashMap.newKeySet();
		activeSessions.add("sess-local-alice|u-alice|" + DOMAIN);

		IdentityPluginRegistry pluginRegistry = new IdentityPluginRegistry(
				List.of(), null, null, new StandardEnvironment(), "");
		UpstreamCredentialStore store = new UpstreamCredentialStore(
				pluginRegistry, Clock.fixed(now, ZoneOffset.UTC),
				(tk, uid, dom) -> activeSessions.contains(tk + "|" + uid + "|" + dom));
		DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
		when(memberships.identity("u-alice", DOMAIN)).thenReturn(user("u-alice", "alice_emp", DOMAIN));
		DataAdapterQueryContexts contexts = new DataAdapterQueryContexts(store, memberships);

		// A QueryGrant with no bound interactive session (scheduled, API key, workflow step) is NON_INTERACTIVE_USER.
		QueryAccessService.Access nonInteractiveGrant = new QueryAccessService.Access(
				new QueryAccessService.GrantUser("u-alice", DOMAIN), new UserDataPermission(),
				JSONObject.of("jti", "jti-scheduled", "userId", "u-alice", "domainId", DOMAIN),
				"oq.sched.sig", now.plusSeconds(120).toEpochMilli());
		AdapterQueryContext scheduledCtx = contexts.fromAccess(nonInteractiveGrant, "partner-api");
		assertEquals(InvocationKind.NON_INTERACTIVE_USER, scheduledCtx.baseContext().invocationKind());
		assertNull(scheduledCtx.originSessionToken());
		assertEquals("alice_emp", scheduledCtx.baseContext().caller().orElseThrow().loginCode());

		// An interactive local/LDAP session WITHOUT upstream credentials still classifies a bound same-user
		// grant as DELEGATED_USER with active originSession, and invalidates immediately on revokeSession.
		store.bindGrant("jti-local-alice", "sess-local-alice", "u-alice", DOMAIN, now.plusSeconds(120));
		store.purgeExpired();
		QueryAccessService.Access delegatedLocalGrant = new QueryAccessService.Access(
				new QueryAccessService.GrantUser("u-alice", DOMAIN), new UserDataPermission(),
				JSONObject.of("jti", "jti-local-alice", "userId", "u-alice", "domainId", DOMAIN),
				"oq.local.sig", now.plusSeconds(120).toEpochMilli());
		AdapterQueryContext delegatedCtx = contexts.fromAccess(delegatedLocalGrant, "partner-api");
		assertEquals(InvocationKind.DELEGATED_USER, delegatedCtx.baseContext().invocationKind());
		assertEquals("sess-local-alice", delegatedCtx.originSessionToken());
		assertTrue(delegatedCtx.isOriginSessionActive());

		// Leaf adapter requesting a required upstream credential receives empty -> CREDENTIAL_REQUIRED.
		PartnerStubAdapter partnerLeaf = new PartnerStubAdapter(
				"partner", Optional.of(new UpstreamCredentialRequest("partner-ontology", PARTNER_URI)), true);
		DataAdapterUpstreamAuthException required = assertThrows(
				DataAdapterUpstreamAuthException.class,
				() -> DslAdapterExecution.execute(
						partnerLeaf, dslFor("Order"), "s-local", DslExecutionMode.RAW, new ArrayList<>(), delegatedCtx));
		assertEquals(Reason.CREDENTIAL_REQUIRED, required.reason());

		// Revoking the credential-less interactive session immediately invalidates liveness and drops DELEGATED_USER.
		store.revokeSession("sess-local-alice");
		assertFalse(delegatedCtx.isOriginSessionActive());
		AdapterQueryContext afterRevoke = contexts.fromAccess(delegatedLocalGrant, "partner-api");
		assertEquals(InvocationKind.NON_INTERACTIVE_USER, afterRevoke.baseContext().invocationKind());
		assertNull(afterRevoke.originSessionToken());
	}

	@Test
	void legacyV1AdapterWithoutContextOverrideContinuesWorkingThroughDefaultMethod() throws Exception {
		AtomicReference<String> receivedDsl = new AtomicReference<>();
		DataAdapter legacyAdapter = new DataAdapter() {
			@Override
			public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) {
				receivedDsl.set(queryJson);
				return "[{\"answer\":[{\"id\":\"legacy-1\"}]}]";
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
		};

		assertFalse(legacyAdapter.resultsDependOnCaller());
		assertTrue(legacyAdapter.upstreamCredentialRequest().isEmpty());

		AdapterQueryContext ctx = AdapterQueryContext.system(DOMAIN, "legacy");
		String out = DslAdapterExecution.execute(legacyAdapter, dslFor("Order"), "s-legacy", DslExecutionMode.RAW, new ArrayList<>(), ctx);
		assertTrue(out.contains("legacy-1"));
		assertNotNull(receivedDsl.get());
	}

	@Test
	void upstreamAuthExceptionsMapToNon401HttpStatusesAndSafeErrorText() {
		BaseControllerAdvice advice = new BaseControllerAdvice();

		ResponseEntity<Map<String, Object>> expired = advice.upstreamDataAuthFailure(
				DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology"));
		assertEquals(HttpStatus.UNPROCESSABLE_ENTITY, expired.getStatusCode());
		assertNotEquals(HttpStatus.UNAUTHORIZED, expired.getStatusCode());
		assertEquals("UPSTREAM_CREDENTIAL_EXPIRED", expired.getBody().get("code"));
		assertEquals("partner-sso", expired.getBody().get("pluginId"));
		assertEquals("partner-ontology", expired.getBody().get("target"));

		ResponseEntity<Map<String, Object>> rejected = advice.upstreamDataAuthFailure(
				DataAdapterUpstreamAuthException.authenticationRejected("partner-sso", "partner-ontology"));
		assertEquals(HttpStatus.UNPROCESSABLE_ENTITY, rejected.getStatusCode());
		assertEquals("UPSTREAM_AUTH_REJECTED", rejected.getBody().get("code"));

		ResponseEntity<Map<String, Object>> denied = advice.upstreamDataAuthFailure(
				DataAdapterUpstreamAuthException.accessDenied("partner-ontology"));
		assertEquals(HttpStatus.FORBIDDEN, denied.getStatusCode());
		assertEquals("UPSTREAM_ACCESS_DENIED", denied.getBody().get("code"));

		ResponseEntity<Map<String, Object>> unavailable = advice.upstreamDataAuthFailure(
				DataAdapterUpstreamAuthException.serviceUnavailable("partner-ontology", new RuntimeException("conn refused")));
		assertEquals(HttpStatus.SERVICE_UNAVAILABLE, unavailable.getStatusCode());
		assertEquals("UPSTREAM_SERVICE_UNAVAILABLE", unavailable.getBody().get("code"));

		DataAdapterUpstreamAuthException wrapped = DataAdapterUpstreamAuthException.credentialRequired("partner-ontology");
		assertEquals(wrapped.getMessage(), ErrorText.queryError(new RuntimeException("outer", wrapped)));
	}
}
