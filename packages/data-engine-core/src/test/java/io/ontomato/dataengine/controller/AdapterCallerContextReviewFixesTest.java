package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import java.net.URI;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import org.springframework.context.ApplicationContext;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.spring.SaTokenContextForSpringInJakartaServlet;
import cn.dev33.satoken.stp.StpLogic;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException.Reason;
import io.ontomato.dataengine.dataAdapter.UpstreamCredentialRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.security.CaseExecutionGuard;
import io.ontomato.dataengine.service.ABCProgramService;
import io.ontomato.dataengine.service.ActionCallerCredential;
import io.ontomato.dataengine.service.ActionPreconditionService;
import io.ontomato.dataengine.service.ActionRuntimeGrant;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PythonAuthority;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.AgentCaller;
import io.ontomato.dataengine.service.agent.AgentExecutionAccess;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.agent.RetrieverAccess;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.UpstreamCredentialTarget;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.identityplugin.UpstreamCredentialStore;
import io.ontomato.dataengine.service.impl.ActionServiceImpl;
import io.ontomato.dataengine.service.impl.LiveInstanceGraph;
import io.ontomato.dataengine.service.impl.WorkflowRunResolver;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SpringBeanUtil;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.FilterChain;

/**
 * Regression tests for caller-context review fixes: proxied interactive token detection,
 * AgentCaller origin propagation, grant-to-grant inheritance, QueryGrantFilter + ActionService
 * grant propagation and non-401 upstream auth errors, InstanceGraphPanelResult upstream code
 * preservation, WorkflowStep interactive suppression, and controller rethrow boundaries.
 */
class AdapterCallerContextReviewFixesTest {

	private static final String DOMAIN = "domain-1";
	private static final String USER_ID = "u-alice";
	private static final URI PARTNER_URI = URI.create("https://ontology.partner.example/api/v1/query");

	private static UserDetail user(String id, String loginCode, String domainId) {
		UserDetail detail = new UserDetail();
		detail.setId(id);
		detail.setLoginCode(loginCode);
		detail.setUserName(loginCode);
		detail.setDomainId(domainId);
		detail.setEnable(true);
		return detail;
	}

	private static UpstreamCredentialStore credentialStore(Instant now, Set<String> activeSessions) {
		IdentityPluginConfig plugin = new IdentityPluginConfig(
				"partner-sso", true, 10, Set.of(Capability.REDIRECT),
				Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of(),
				List.of(new UpstreamCredentialTarget(
						"partner-ontology",
						Set.of("partner-api"),
						Set.of("https://ontology.partner.example/api/v1"))));
		IdentityPluginRegistry registry = new IdentityPluginRegistry(
				List.of(plugin), null, null, new StandardEnvironment(), "");
		return new UpstreamCredentialStore(
				registry,
				Clock.fixed(now, ZoneOffset.UTC),
				(tk, uid, dom) -> activeSessions.contains(tk + "|" + uid + "|" + dom));
	}

	private record SaTokenHarness(String token, Runnable cleanup) implements AutoCloseable {
		@Override
		public void close() {
			cleanup.run();
		}
	}

	private static SaTokenHarness withInteractiveSession(UserDetail userDetail, MockHttpServletRequest request) {
		var prevConfig = SaManager.getConfig();
		var prevDao = SaManager.getSaTokenDao();
		var prevContext = SaManager.getSaTokenContext();
		var prevLogic = StpUtil.getStpLogic();
		var prevAttrs = RequestContextHolder.getRequestAttributes();
		var prevSpringCtx = (ApplicationContext) ReflectionTestUtils.getField(SpringBeanUtil.class, "applicationContext");

		UserPermissionSvc permissions = mock(UserPermissionSvc.class);
		when(permissions.restoreLoginUser(userDetail.getId(), userDetail.getDomainId())).thenReturn(userDetail);
		SaTokenIdentityService identityBean = mock(SaTokenIdentityService.class);
		when(identityBean.getCurrentUser()).thenReturn(userDetail);
		ApplicationContext appContext = mock(ApplicationContext.class);
		when(appContext.getBean(UserPermissionSvc.class)).thenReturn(permissions);
		when(appContext.getBean(SaTokenIdentityService.class)).thenReturn(identityBean);
		new SpringBeanUtil().setApplicationContext(appContext);

		SaManager.setConfig(new SaTokenConfig().setTokenName("tk").setIsPrint(false).setDataRefreshPeriod(-1));
		SaManager.setSaTokenDao(new SaTokenDaoDefaultImpl());
		SaManager.setSaTokenContext(new SaTokenContextForSpringInJakartaServlet());
		StpUtil.setStpLogic(new StpLogic("login"));

		MockHttpServletRequest loginReq = new MockHttpServletRequest();
		RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(loginReq, new MockHttpServletResponse()));
		if (userDetail.getDomainId() != null && (userDetail.getMembershipId() == null || userDetail.getMembershipId().isBlank())) {
			userDetail.setMembershipId("test-membership-" + userDetail.getId());
		}
		StpUtil.login(userDetail.getId());
		String token = StpUtil.getTokenValue();
		StpUtil.getTokenSession().set(SystemUtils.USER_KEY, userDetail);
		if (userDetail.getDomainId() != null) {
			StpUtil.getTokenSession().set(SaTokenSession.MEMBERSHIP_ID, userDetail.getMembershipId());
		}

		request.addHeader("tk", token);
		RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request, new MockHttpServletResponse()));

		return new SaTokenHarness(token, () -> {
			if (prevAttrs == null) RequestContextHolder.resetRequestAttributes();
			else RequestContextHolder.setRequestAttributes(prevAttrs);
			ReflectionTestUtils.setField(SpringBeanUtil.class, "applicationContext", prevSpringCtx);
			if (prevLogic != null) StpUtil.setStpLogic(prevLogic);
			if (prevContext != null) SaManager.setSaTokenContext(prevContext);
			if (prevDao != null) SaManager.setSaTokenDao(prevDao);
			if (prevConfig != null) SaManager.setConfig(prevConfig);
		});
	}

	@Test
	void saTokenSessionAcceptsProxiedQueryServiceTokenAndBlocksNonInteractiveHeaders() {
		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		MockHttpServletRequest request = new MockHttpServletRequest("POST", "/internal/workbench-panel-reads");
		request.addHeader(WorkbenchServiceAuthentication.HEADER, "internal-service-secret");

		try (SaTokenHarness session = withInteractiveSession(alice, request)) {
			// Proxied Workbench / Agent Runtime call carrying X-Ontomato-Query-Service-Token + interactive tk succeeds.
			assertEquals(session.token(), SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));
			// Wrong user or domain is rejected.
			assertNull(SaTokenSession.currentInteractiveTokenFor("u-bob", DOMAIN));
			assertNull(SaTokenSession.currentInteractiveTokenFor(USER_ID, "other-domain"));

			// QueryGrant request attribute blocks interactive token inheritance.
			request.setAttribute(QueryGrantService.ATTRIBUTE, JSONObject.of("jti", "g-1"));
			assertNull(SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));
			request.removeAttribute(QueryGrantService.ATTRIBUTE);
			assertEquals(session.token(), SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));

			// API Key request attribute blocks interactive token inheritance.
			ApiKeyRequest.bind(request, alice, -1);
			assertNull(SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));
			request.removeAttribute(ApiKeyRequest.class.getName());
			assertEquals(session.token(), SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));

			// Same-user interactive agent callback keeps interactive session and classifies as DELEGATED_USER.
			request.addHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER, "agent-run-1");
			assertEquals(session.token(), SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));
			DataAdapterQueryContexts queryContexts = new DataAdapterQueryContexts(null, null);
			assertEquals(
					io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind.DELEGATED_USER,
					queryContexts.fromUser(alice, null).baseContext().invocationKind());

			// Application share links never inherit an interactive session even when the browser has a tk cookie/header.
			request.addHeader(io.ontomato.dataengine.applications.ApplicationShareLinks.HEADER, "share-token-1");
			assertNull(SaTokenSession.currentInteractiveTokenFor(USER_ID, DOMAIN));
			assertEquals(
					io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind.NON_INTERACTIVE_USER,
					queryContexts.fromUser(alice, null).baseContext().invocationKind());
		}
	}

	@Test
	void agentCallerPreservesOriginSessionAndIssueForTargetInheritsParentGrant() {
		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		UserDetail bot = user("u-bot", "bot_exec", DOMAIN);
		MockHttpServletRequest request = new MockHttpServletRequest("POST", "/platform/agent-channel/prepare");
		request.addHeader(WorkbenchServiceAuthentication.HEADER, "internal-service-secret");

		try (SaTokenHarness session = withInteractiveSession(alice, request)) {
			String runId = UUID.randomUUID().toString();
			JdbcTemplate jdbc = mock(JdbcTemplate.class);
			when(jdbc.queryForList(contains("ontology_retrieval_callers"), eq(UUID.fromString(runId)), eq(DOMAIN)))
					.thenReturn(List.of(Map.of(
							"user_id", USER_ID,
							"domain_id", DOMAIN,
							"deadline", new Timestamp(System.currentTimeMillis() + 60_000))));
			when(jdbc.queryForList(contains("input_hash<>''"), any(), eq(USER_ID), eq(DOMAIN)))
					.thenReturn(List.of());

			SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
			when(identity.getCurrentUser()).thenReturn(alice);
			ScheduleIdentity identities = mock(ScheduleIdentity.class);
			UserDataPermission permission = new UserDataPermission();
			permission.setFullData(true);
			when(identities.dataPermission(DOMAIN, USER_ID)).thenReturn(permission);
			when(identities.dataPermission(DOMAIN, "u-bot")).thenReturn(permission);
			RetrieverAccess retrieverAccess = mock(RetrieverAccess.class);
			AgentExecutionAccess executions = mock(AgentExecutionAccess.class);
			when(executions.require(DOMAIN, "u-bot")).thenReturn(bot);

			AgentCaller caller = new AgentCaller(jdbc, identities, identity, retrieverAccess);
			ReflectionTestUtils.setField(caller, "executions", executions);

			JSONObject ref = JSONObject.of("id", runId, "domainId", DOMAIN);
			JSONObject authority = JSONObject.of("classNames", List.of("Order"), "executionKind", "live");
			JSONObject root = JSONObject.of("runId", runId);

			// Same-principal interactive execution preserves originSessionToken.
			var samePrincipalCtx = caller.retrieval(ref, DOMAIN, "en", authority, null, root, null, true);
			assertEquals(session.token(), samePrincipalCtx.access().originSessionToken());

			// Independent execution account suppresses originSessionToken.
			var independentCtx = caller.retrieval(ref, DOMAIN, "en", authority, null, root,
					JSONObject.of("userId", "u-bot", "domainId", DOMAIN), true);
			assertNull(independentCtx.access().originSessionToken());

			// QueryGrantService.issueForTarget binds interactive origin, then inherits grant-to-grant.
			Instant now = Instant.now();
			Set<String> activeSessions = ConcurrentHashMap.newKeySet();
			activeSessions.add(session.token() + "|" + USER_ID + "|" + DOMAIN);
			UpstreamCredentialStore store = credentialStore(now, activeSessions);
			store.bindPendingTicket("t-1", "partner-sso", USER_ID, DOMAIN,
					List.of(new UpstreamCredential("partner-ontology", "alice-upstream-tok", now.plusSeconds(300))),
					Duration.ofSeconds(60));
			store.activateSessionFromTicket("t-1", session.token(), USER_ID, DOMAIN);

			JdbcTemplate grantJdbc = mock(JdbcTemplate.class);
			when(grantJdbc.queryForObject(contains("id=? AND run_id=?"), eq(Integer.class),
					anyString(), anyString(), anyString(), anyLong())).thenReturn(1);
			QueryGrantService grants = new QueryGrantService(
					grantJdbc, "test-signing-key", new WorkbenchServiceAuthentication("internal"), store);

			long parentExpiry = now.plusSeconds(120).toEpochMilli();
			String parentToken = grants.issueForTarget("retrieval-exploration", runId, parentExpiry,
					samePrincipalCtx.access(), new JSONObject());
			JSONObject parentClaims = grants.verify(parentToken, runId);
			String parentJti = parentClaims.getString("jti");

			UpstreamCredentialRequest credReq = new UpstreamCredentialRequest("partner-ontology", PARTNER_URI);
			assertEquals("alice-upstream-tok",
					store.resolveForGrant(parentJti, USER_ID, DOMAIN, "partner-api", credReq).orElseThrow().token());

			// Child grant issued from parent grant-backed Access (no originSessionToken) inherits via inheritGrant.
			QueryAccessService.Access parentGrantAccess = new QueryAccessService.Access(
					alice, permission, parentClaims, parentToken, parentExpiry)
					.withExecution(null, USER_ID);
			assertNull(parentGrantAccess.originSessionToken());
			String childRunId = UUID.randomUUID().toString();
			String childToken = grants.issueForTarget("ontology-generation", childRunId,
					now.plusSeconds(180).toEpochMilli(), parentGrantAccess, new JSONObject());
			JSONObject childClaims = grants.verify(childToken, childRunId);
			String childJti = childClaims.getString("jti");

			assertEquals("alice-upstream-tok",
					store.resolveForGrant(childJti, USER_ID, DOMAIN, "partner-api", credReq).orElseThrow().token());
		}
	}

	@Test
	void queryGrantFilterAndActionServicePropagateGrantAndMapUpstreamAuthToNon401() throws Exception {
		Instant now = Instant.now();
		Set<String> activeSessions = ConcurrentHashMap.newKeySet();
		activeSessions.add("sess-alice|" + USER_ID + "|" + DOMAIN);
		UpstreamCredentialStore store = credentialStore(now, activeSessions);
		store.bindPendingTicket("t-act", "partner-sso", USER_ID, DOMAIN,
				List.of(new UpstreamCredential("partner-ontology", "alice-action-tok", now.plusSeconds(300))),
				Duration.ofSeconds(60));
		store.activateSessionFromTicket("t-act", "sess-alice", USER_ID, DOMAIN);

		JdbcTemplate grantJdbc = mock(JdbcTemplate.class);
		when(grantJdbc.queryForObject(contains("id=? AND run_id=?"), eq(Integer.class),
				anyString(), anyString(), anyString(), anyLong())).thenReturn(1);
		QueryGrantService grants = new QueryGrantService(
				grantJdbc, "test-signing-key", new WorkbenchServiceAuthentication("internal"), store);

		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		Action action = publishedActionWithTarget("act-approve", "Order", "order_id");
		ActionDao actionDao = mock(ActionDao.class);
		FunctionDao functionDao = mock(FunctionDao.class);
		when(actionDao.queryById("act-approve")).thenReturn(new Object[] { action, action.getFunction().getId() });
		when(functionDao.queryById(action.getFunction().getId())).thenReturn(action.getFunction());
		ActionAuthorization authz = mock(ActionAuthorization.class);
		when(authz.requireExecution(any(), any(), any(), any())).thenReturn(MemberCapabilityGrantLookup.Admission.ALL);
		UserPermissionSvc dataPermissions = mock(UserPermissionSvc.class);
		UserDataPermission perm = new UserDataPermission();
		perm.setFullData(true);
		when(dataPermissions.getDataPermission(USER_ID, DOMAIN)).thenReturn(perm);
		OntologyQueryService queries = mock(OntologyQueryService.class);

		ActionServiceImpl actionService = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
		ReflectionTestUtils.setField(actionService, "actionDao", actionDao);
		ReflectionTestUtils.setField(actionService, "functionDao", functionDao);
		ReflectionTestUtils.setField(actionService, "authorization", authz);
		ReflectionTestUtils.setField(actionService, "dataPermissions", dataPermissions);
		ReflectionTestUtils.setField(actionService, "queries", queries);
		ReflectionTestUtils.setField(actionService, "langService", mock(LangService.class));

		String runId = UUID.randomUUID().toString();
		ActionRuntimeGrant runtimeGrant = new ActionRuntimeGrant(
				DOMAIN, USER_ID, "act-approve", new ActionRuntimeGrant.Row("Order", "O-42"), null);
		PythonAuthority authority = PythonAuthority.write(USER_ID, DOMAIN, null)
				.withWriteClasses(List.of("Order"))
				.withAction(runtimeGrant)
				.withOriginSessionToken("sess-alice")
				.forExecution(runId);
		String token = grants.issueExecution(authority, runId, now.plusSeconds(120).toEpochMilli());
		String expectedJti = grants.verify(token, runId).getString("jti");

		AgentExecutionAccess executions = mock(AgentExecutionAccess.class);
		when(executions.requireMember(DOMAIN, USER_ID)).thenReturn(alice);
		QueryGrantFilter filter = new QueryGrantFilter(grants, executions, mock(SaTokenIdentityService.class));
		DefaultListableBeanFactory beans = new DefaultListableBeanFactory();
		beans.registerSingleton("actionService", actionService);
		ReflectionTestUtils.setField(filter, "actionOwners", beans.getBeanProvider(ActionRuntimeGrant.Owner.class));

		// 1. Active QueryGrant is propagated into actionTargetExists so delegated credentials work.
		AtomicReference<QueryAccessService.Access> capturedAccess = new AtomicReference<>();
		when(queries.actionTargetExists(eq(action.getTarget()), eq("O-42"), any(), any())).thenAnswer(inv -> {
			capturedAccess.set(inv.getArgument(3));
			return true;
		});

		MockHttpServletRequest okReq = new MockHttpServletRequest("POST", "/ontology/query/execute-dsl");
		okReq.addHeader("tk", token);
		okReq.addHeader("X-Ontomato-Run-Id", runId);
		MockHttpServletResponse okRes = new MockHttpServletResponse();
		FilterChain okChain = mock(FilterChain.class);
		filter.doFilter(okReq, okRes, okChain);
		verify(okChain).doFilter(okReq, okRes);
		assertNotNull(capturedAccess.get());
		assertNotNull(capturedAccess.get().grant());
		assertEquals(expectedJti, capturedAccess.get().grant().getString("jti"));

		// 2. DataAdapterUpstreamAuthException during requireCurrent maps to non-401 HTTP 422/403/503.
		record Case(DataAdapterUpstreamAuthException ex, int status) {}
		List<Case> cases = List.of(
				new Case(DataAdapterUpstreamAuthException.credentialRequired("partner-ontology"), 422),
				new Case(DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology"), 422),
				new Case(DataAdapterUpstreamAuthException.authenticationRejected("partner-sso", "partner-ontology"), 422),
				new Case(DataAdapterUpstreamAuthException.accessDenied("partner-ontology"), 403),
				new Case(DataAdapterUpstreamAuthException.serviceUnavailable("partner-ontology", null), 503));
		for (Case c : cases) {
			when(queries.actionTargetExists(eq(action.getTarget()), eq("O-42"), any(), any())).thenThrow(c.ex());
			MockHttpServletRequest req = new MockHttpServletRequest("POST", "/ontology/query/execute-dsl");
			req.addHeader("tk", token);
			req.addHeader("X-Ontomato-Run-Id", runId);
			MockHttpServletResponse res = new MockHttpServletResponse();
			FilterChain chain = mock(FilterChain.class);
			filter.doFilter(req, res, chain);
			verifyNoInteractions(chain);
			assertEquals(c.status(), res.getStatus(), c.ex().code());
			assertNotEquals(401, res.getStatus());
			assertNotEquals(500, res.getStatus());
			JSONObject body = JSONObject.parseObject(res.getContentAsString());
			assertEquals(false, body.getBoolean("success"));
			assertEquals(c.ex().code(), body.getString("code"));
			assertEquals(c.ex().getMessage(), body.getString("message"));
			assertEquals(c.ex().pluginId(), body.getString("pluginId"));
			assertEquals(c.ex().target(), body.getString("target"));
		}
	}

	@Test
	void instanceGraphPanelResultPreservesAllUpstreamCodesAndMessages() {
		LangService lang = mock(LangService.class);
		when(lang.get(anyString(), anyString())).thenAnswer(inv -> inv.getArgument(1));
		InstanceGraphPanelResult result = new InstanceGraphPanelResult(lang, "en");

		List<DataAdapterUpstreamAuthException> errors = List.of(
				DataAdapterUpstreamAuthException.credentialRequired("partner-ontology"),
				DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology"),
				DataAdapterUpstreamAuthException.authenticationRejected("partner-sso", "partner-ontology"),
				DataAdapterUpstreamAuthException.accessDenied("partner-ontology"),
				DataAdapterUpstreamAuthException.serviceUnavailable("partner-ontology", null));

		for (DataAdapterUpstreamAuthException ex : errors) {
			assertTrue(LiveInstanceGraph.isClassFailureCode(ex.code()), ex.code());
			JSONObject reply = JSONObject.of("success", false, "code", ex.code(), "message", ex.getMessage());
			OwnerRefusal refusal = assertThrows(
					OwnerRefusal.class,
					() -> result.answer("instanceGraphOverview", new JSONObject(), reply));
			assertEquals(ex.code(), refusal.code());
			assertEquals(ex.getMessage(), refusal.getMessage());
			assertNotEquals("panels.objectDetail.graphReadFailed", refusal.getMessage());
		}

		// Per-relation upstream failure preserves meaningful upstream reason instead of collapsing to generic relation failure.
		JSONObject overviewReply = JSONObject.of(
				"success", true,
				"status", "READY",
				"data", JSONObject.of(
						"version", "v1",
						"sampleToken", "tok",
						"nodeCount", 0,
						"relationTypes", new JSONArray(),
						"overviewNodes", new JSONArray(),
						"classes", JSONArray.of(JSONObject.of(
								"class", "Order",
								"classLabel", "Order",
								"status", "unavailable",
								"reasonCode", Reason.CREDENTIAL_EXPIRED.code(),
								"sampleCount", 0)),
						"relations", JSONArray.of(JSONObject.of(
								"relationKind", "placed_by",
								"status", "unavailable",
								"edgeCount", 0,
								"reasonCode", Reason.AUTHENTICATION_REJECTED.code()))));
		JSONObject overview = (JSONObject) result.answer("instanceGraphOverview", new JSONObject(), overviewReply);
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> groups = (List<Map<String, Object>>) overview.get("groups");
		assertEquals(
				DataAdapterUpstreamAuthException.credentialExpired(null, null).getMessage(),
				groups.getFirst().get("reason"));
		@SuppressWarnings("unchecked")
		List<JSONObject> relations = (List<JSONObject>) overview.get("relations");
		assertEquals(
				DataAdapterUpstreamAuthException.authenticationRejected(null, null).getMessage(),
				relations.getFirst().getString("reason"));
	}

	@Test
	void workflowStepSuppressesInteractiveTokenInActionServiceControllerAndQueryGrantService() throws Exception {
		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		MockHttpServletRequest request = new MockHttpServletRequest("POST", "/action/execute");

		try (SaTokenHarness session = withInteractiveSession(alice, request)) {
			// 1. ActionServiceImpl suppresses originSessionToken for WorkflowStep while keeping it for Standalone.
			Action action = publishedActionWithTarget("act-ship", "Order", "order_id");
			ActionDao actionDao = mock(ActionDao.class);
			FunctionDao functionDao = mock(FunctionDao.class);
			when(actionDao.queryById("act-ship")).thenReturn(new Object[] { action, action.getFunction().getId() });
			when(functionDao.queryById(action.getFunction().getId())).thenReturn(action.getFunction());
			ActionAuthorization authz = mock(ActionAuthorization.class);
			when(authz.requireExecution(any(), any(), any(), any())).thenReturn(MemberCapabilityGrantLookup.Admission.ALL);
			OntologyQueryService queries = mock(OntologyQueryService.class);
			when(queries.actionTargetExists(any(), anyString(), any(), any())).thenReturn(true);
			ActionPreconditionService preconditions = mock(ActionPreconditionService.class);
			when(preconditions.evaluate(any(), any(), any(), any(), any()))
					.thenReturn(new ActionPreconditionService.Verdict(true, List.of()));
			when(preconditions.evaluate(any(), any(), any(), any(), any(), eq(false)))
					.thenReturn(new ActionPreconditionService.Verdict(true, List.of()));
			ABCProgramService programs = mock(ABCProgramService.class);
			when(programs.execute(any(), any(Function.class), any(), any(), any(), any(), anyInt(), any(), any()))
					.thenReturn(new Object[] { null, new PythonExecuteResult() });
			MemberIdentitySnapshotLookup snapshots = mock(MemberIdentitySnapshotLookup.class);
			when(snapshots.snapshot(any(), any())).thenReturn(new JSONObject());

			ActionServiceImpl actionService = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
			ReflectionTestUtils.setField(actionService, "actionDao", actionDao);
			ReflectionTestUtils.setField(actionService, "functionDao", functionDao);
			ReflectionTestUtils.setField(actionService, "authorization", authz);
			ReflectionTestUtils.setField(actionService, "queries", queries);
			ReflectionTestUtils.setField(actionService, "preconditions", preconditions);
			ReflectionTestUtils.setField(actionService, "abcProgramService", programs);
			ReflectionTestUtils.setField(actionService, "identitySnapshots", snapshots);
			ReflectionTestUtils.setField(actionService, "workflowRuns", mock(WorkflowRunResolver.class));
			ReflectionTestUtils.setField(actionService, "langService", mock(LangService.class));

			UserDataPermission perm = new UserDataPermission();
			perm.setFullData(true);
			WorkflowStep wfStep = new WorkflowStep("wf-1", 1, 1, "wf-run-1", "Order", "O-1");
			actionService.execute("act-ship", JSONObject.of("order_id", "O-1"), "en", alice, perm, 1,
					ExecutionTarget.LIVE, wfStep, ActionCallerCredential.none());
			actionService.execute("act-ship", JSONObject.of("order_id", "O-1"), "en", alice, perm, 1,
					ExecutionTarget.LIVE, new Standalone(), ActionCallerCredential.ofToken(session.token()));

			ArgumentCaptor<QueryAccessService.Access> accessCaptor = ArgumentCaptor.forClass(QueryAccessService.Access.class);
			verify(queries, times(2)).actionTargetExists(eq(action.getTarget()), eq("O-1"), any(), accessCaptor.capture());
			assertNull(accessCaptor.getAllValues().get(0).originSessionToken(), "WorkflowStep must suppress interactive token");
			assertEquals(session.token(), accessCaptor.getAllValues().get(1).originSessionToken(), "Standalone keeps interactive token");
			verify(preconditions).evaluate(eq(action), any(), eq(alice), eq(perm), eq(ExecutionTarget.LIVE), eq(false));

			// 2. QueryGrantService never binds interactive upstream origin for WorkflowStep actions.
			Instant now = Instant.now();
			Set<String> activeSessions = ConcurrentHashMap.newKeySet();
			activeSessions.add(session.token() + "|" + USER_ID + "|" + DOMAIN);
			UpstreamCredentialStore store = credentialStore(now, activeSessions);
			store.bindPendingTicket("t-wf", "partner-sso", USER_ID, DOMAIN,
					List.of(new UpstreamCredential("partner-ontology", "alice-tok", now.plusSeconds(300))),
					Duration.ofSeconds(60));
			store.activateSessionFromTicket("t-wf", session.token(), USER_ID, DOMAIN);
			JdbcTemplate grantJdbc = mock(JdbcTemplate.class);
			when(grantJdbc.queryForObject(contains("id=? AND run_id=?"), eq(Integer.class),
					anyString(), anyString(), anyString(), anyLong())).thenReturn(1);
			QueryGrantService grants = new QueryGrantService(
					grantJdbc, "test-signing-key", new WorkbenchServiceAuthentication("internal"), store);
			String wfRun = UUID.randomUUID().toString();
			ActionRuntimeGrant wfActionGrant = ActionRuntimeGrant.capture(action, alice, JSONObject.of("order_id", "O-1"), wfStep);
			PythonAuthority wfAuthority = PythonAuthority.write(USER_ID, DOMAIN, null)
					.withWriteClasses(List.of("Order"))
					.withAction(wfActionGrant)
					.withCallerToken(session.token())
					.withOriginSessionToken(session.token())
					.forExecution(wfRun);
			String wfToken = grants.issueExecution(wfAuthority, wfRun, now.plusSeconds(120).toEpochMilli());
			String wfJti = grants.verify(wfToken, wfRun).getString("jti");
			assertTrue(store.originSessionForGrant(wfJti, USER_ID, DOMAIN).isEmpty());

			// 3. ActionController passes ActionCallerCredential.none() for WorkflowStep and rethrows upstream auth errors.
			AgentExecutionScope scope = mock(AgentExecutionScope.class);
			when(scope.target(any(), any(), any(), any())).thenReturn(ExecutionTarget.LIVE);
			ActionController controller = new ActionController(scope);
			ActionService mockedActionService = mock(ActionService.class);
			SaTokenIdentityService idSvc = mock(SaTokenIdentityService.class);
			when(idSvc.getCurrentUserDataPermission()).thenReturn(perm);
			when(idSvc.getCurrentCredentialExpiresAt()).thenReturn(System.currentTimeMillis() + 60_000L);
			CaseExecutionGuard guard = mock(CaseExecutionGuard.class);
			when(guard.resolve(eq(request), eq("act-ship"), anyString(), eq(alice))).thenReturn(wfStep);
			BusinessConfigService bizCfg = mock(BusinessConfigService.class);
			BusinessConfig cfg = new BusinessConfig();
			cfg.setDslCookerTimeout(60_000L);
			when(bizCfg.get(DOMAIN)).thenReturn(cfg);
			when(mockedActionService.queryById("act-ship")).thenReturn(action);
			when(mockedActionService.execute(any(), any(), any(), any(), any(), anyInt(), any(), any(), any()))
					.thenReturn(new PythonExecuteResult());
			ReflectionTestUtils.setField(controller, "actionService", mockedActionService);
			ReflectionTestUtils.setField(controller, "identityService", idSvc);
			ReflectionTestUtils.setField(controller, "caseExecutionGuard", guard);
			ReflectionTestUtils.setField(controller, "businessConfigService", bizCfg);
			ReflectionTestUtils.setField(controller, "langService", mock(LangService.class));

			controller.execute("en", request, "act-ship", "{\"order_id\":\"O-1\"}", null, null);
			verify(mockedActionService).execute(eq("act-ship"), any(), eq("en"), eq(alice), eq(perm), anyInt(),
					eq(ExecutionTarget.LIVE), eq(wfStep), eq(ActionCallerCredential.none()));

			when(mockedActionService.execute(any(), any(), any(), any(), any(), anyInt(), any(), any(), any()))
					.thenThrow(DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology"));
			DataAdapterUpstreamAuthException rethrown = assertThrows(
					DataAdapterUpstreamAuthException.class,
					() -> controller.execute("en", request, "act-ship", "{\"order_id\":\"O-1\"}", null, null));
			assertEquals(Reason.CREDENTIAL_EXPIRED, rethrown.reason());
		}
	}

	@Test
	void adminMetricViewAbcControllersRethrowUpstreamAuthAndPreconditionForwardsLiveTarget() throws Exception {
		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		MockHttpServletRequest request = new MockHttpServletRequest("POST", "/admin/queryDistinctAttrValue");

		try (SaTokenHarness session = withInteractiveSession(alice, request)) {
			UserDataPermission perm = new UserDataPermission();
			perm.setFullData(true);
			SaTokenIdentityService idSvc = mock(SaTokenIdentityService.class);
			when(idSvc.getCurrentUserDataPermission()).thenReturn(perm);
			when(idSvc.getCurrentCredentialExpiresAt()).thenReturn(System.currentTimeMillis() + 60_000L);

			// 1. AdminController resolves explicit caller AdapterQueryContext and rethrows DataAdapterUpstreamAuthException.
			AdminController adminController = new AdminController();
			AdminService adminService = mock(AdminService.class);
			DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
			DataAdapterQueryContexts contexts = new DataAdapterQueryContexts(null, memberships);
			ReflectionTestUtils.setField(adminController, "adminService", adminService);
			ReflectionTestUtils.setField(adminController, "identityService", idSvc);
			ReflectionTestUtils.setField(adminController, "adapterQueryContexts", contexts);
			when(adminService.queryDistinctAttrValue(eq("Order"), eq("status"), any(), anyInt(), eq(perm), eq(DOMAIN), any()))
					.thenThrow(DataAdapterUpstreamAuthException.credentialRequired("partner-ontology"));
			assertThrows(DataAdapterUpstreamAuthException.class,
					() -> adminController.queryDistinctAttrValue(JSONObject.of("className", "Order", "attrName", "status")));
			ArgumentCaptor<AdapterQueryContext> ctxCaptor = ArgumentCaptor.forClass(AdapterQueryContext.class);
			verify(adminService).queryDistinctAttrValue(eq("Order"), eq("status"), any(), anyInt(), eq(perm), eq(DOMAIN), ctxCaptor.capture());
			assertEquals(InvocationKind.INTERACTIVE_USER, ctxCaptor.getValue().baseContext().invocationKind());
			assertEquals(session.token(), ctxCaptor.getValue().originSessionToken());

			// 2. MetricViewController & ABCProgramController rethrow DataAdapterUpstreamAuthException.
			BusinessConfigService bizCfg = mock(BusinessConfigService.class);
			BusinessConfig cfg = new BusinessConfig();
			cfg.setDslCookerTimeout(60_000L);
			when(bizCfg.get(DOMAIN)).thenReturn(cfg);

			AgentExecutionScope execScope = mock(AgentExecutionScope.class);
			when(execScope.target(any(), any(), any(), any())).thenReturn(ExecutionTarget.LIVE);
			MetricViewController metricController = new MetricViewController(execScope);
			MetricViewService metricService = mock(MetricViewService.class);
			ReflectionTestUtils.setField(metricController, "identityService", idSvc);
			ReflectionTestUtils.setField(metricController, "metricViewService", metricService);
			ReflectionTestUtils.setField(metricController, "businessConfigService", bizCfg);
			when(metricService.execute(any(), any(), any(), any(), any(), any(), any(), anyInt(), any()))
					.thenThrow(DataAdapterUpstreamAuthException.accessDenied("partner-ontology"));
			assertThrows(DataAdapterUpstreamAuthException.class,
					() -> metricController.execute("en", JSONObject.of("id", "mv-1"), request));

			ABCProgramController abcController = new ABCProgramController();
			ABCProgramService abcService = mock(ABCProgramService.class);
			ReflectionTestUtils.setField(abcController, "identityService", idSvc);
			ReflectionTestUtils.setField(abcController, "abcProgramService", abcService);
			ReflectionTestUtils.setField(abcController, "businessConfigService", bizCfg);
			when(abcService.execute(anyString(), any(), eq(USER_ID), eq(perm), eq("en"), anyInt(), eq(DOMAIN)))
					.thenThrow(DataAdapterUpstreamAuthException.serviceUnavailable("partner-ontology", null));
			assertThrows(DataAdapterUpstreamAuthException.class,
					() -> abcController.execute("en", new JSONObject()));

			// 3. ActionPreconditionService forwards target on live (!target.testing()) reads so independent executor suppresses interactive token.
			DslService dsl = mock(DslService.class);
			AdminService ruleAdmin = mock(AdminService.class);
			when(ruleAdmin.getJSONRule(DOMAIN)).thenReturn(Map.of(
					"classDef", List.of(Map.of("className", "Order", "attrs", List.of(
							Map.of("name", "id", "primaryKey", true),
							Map.of("name", "status", "type", "varchar"))))));
			when(dsl.executeInternal(any(), any(), any(), any())).thenReturn(Map.of(
					"data", JSONArray.of(JSONObject.of("answer", JSONArray.of(JSONObject.of("status", "open"))))));
			ActionPreconditionService preconditions = new ActionPreconditionService(dsl, ruleAdmin, mock(OntologyQueryService.class));
			ReflectionTestUtils.setField(preconditions, "adapterQueryContexts", contexts);

			Action action = new Action();
			action.setDomainId(DOMAIN);
			action.setSubmissionCriteria(JSONObject.of("conditions", JSONArray.of(JSONObject.of(
					"kind", "PROPERTY", "objectParameter", "order_id", "className", "Order",
					"field", "status", "operator", "=", "value", "open", "message", "must be open"))));
			ExecutionTarget independentLiveTarget = new ExecutionTarget(
					null, null, List.of(), null, "u-bot", USER_ID, false, ExecutionTarget.ClassScopeMode.CALLER);
			assertTrue(preconditions.evaluate(action, JSONObject.of("order_id", "O-1"), alice, perm, independentLiveTarget).satisfied());
			ArgumentCaptor<AdapterQueryContext> preCtx = ArgumentCaptor.forClass(AdapterQueryContext.class);
			verify(dsl).executeInternal(any(), eq(perm), eq(alice), preCtx.capture());
			assertEquals(InvocationKind.NON_INTERACTIVE_USER, preCtx.getValue().baseContext().invocationKind());
			assertNull(preCtx.getValue().originSessionToken());

			// 4. EpistemeAuthority.access(User) preserves interactive originSessionToken.
			UserPermissionSvc permSvc = mock(UserPermissionSvc.class);
			when(permSvc.getDataPermission(USER_ID, DOMAIN)).thenReturn(perm);
			var epistemeAuthority = new io.ontomato.dataengine.episteme.EpistemeAuthority(
					mock(OntologyQueryService.class), permSvc, ruleAdmin);
			QueryAccessService.Access epistemeAccess = epistemeAuthority.access(alice);
			assertEquals(session.token(), epistemeAccess.originSessionToken());

			// 5. QueryOutputService.scoped, OntologyGenerationService.executionAccess, PlatformAuthoringService.executionAccess,
			// and GenerationOperations.external preserve originSessionToken / parent grant.
			var queryOutputs = new io.ontomato.dataengine.service.QueryOutputService(
					null, null, null, null, null);
			QueryAccessService.Access sourceAccess = new QueryAccessService.Access(alice, perm, null, null, null)
					.withOriginSessionToken(session.token());
			QueryAccessService.Access scopedAccess = ReflectionTestUtils.invokeMethod(
					queryOutputs, "scoped", sourceAccess, List.of("Order"));
			assertEquals(session.token(), scopedAccess.originSessionToken());

			var genService = new io.ontomato.dataengine.service.agent.OntologyGenerationService(
					null, null, null, null, null, null, null, permSvc, null, null);
			QueryAccessService.Access genInteractive = genService.executionAccess(DOMAIN);
			assertEquals(session.token(), genInteractive.originSessionToken());

			var authoringService = new io.ontomato.dataengine.service.agent.PlatformAuthoringService(
					null, null, null, null, null, null, null, idSvc, permSvc, null, null, null, null, null);
			var sameRun = new io.ontomato.dataengine.service.agent.PlatformAuthoringService.Run(
					UUID.randomUUID().toString(), UUID.randomUUID().toString(),
					new io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner(USER_ID, DOMAIN),
					USER_ID, List.of("Order"), JSONObject.of("kind", "live"));
			QueryAccessService.Access authoringAccess = ReflectionTestUtils.invokeMethod(
					authoringService, "executionAccess", sameRun);
			assertEquals(session.token(), authoringAccess.originSessionToken());

			// 6. DataAdapterQueryContexts and QueryAccessService depend on DomainMembershipSvc, never UserSvc (no bean cycle).
			for (var field : DataAdapterQueryContexts.class.getDeclaredFields()) {
				assertNotEquals(io.ontomato.dataengine.service.sys.UserSvc.class, field.getType());
			}
			for (var field : QueryAccessService.class.getDeclaredFields()) {
				assertNotEquals(io.ontomato.dataengine.service.sys.UserSvc.class, field.getType());
			}

			// 7. AdminServiceImpl.queryDistinctAttrValue passes explicit caller context and rethrows DataAdapterUpstreamAuthException.
			var adminImpl = new io.ontomato.dataengine.service.impl.AdminServiceImpl();
			var ruleDao = mock(io.ontomato.dataengine.dao.JSONRuleDao.class);
			when(ruleDao.query(DOMAIN)).thenReturn(Map.of("classDef", List.of(Map.of(
					"className", "Order",
					"attrs", List.of(
							Map.of("name", "id", "primaryKey", true),
							Map.of("name", "status", "type", "varchar"))))));
			var adapterRegistry = mock(io.ontomato.dataengine.dataAdapter.DataAdapterRegistry.class);
			var failingAdapter = mock(io.ontomato.dataengine.dataAdapter.DataAdapter.class);
			AtomicReference<io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext> observedAdminCtx = new AtomicReference<>();
			when(failingAdapter.executeDsl(anyString(), any(), any(), anyList(), any())).thenAnswer(inv -> {
				observedAdminCtx.set(inv.getArgument(4));
				throw DataAdapterUpstreamAuthException.credentialExpired("partner-sso", "partner-ontology");
			});
			when(adapterRegistry.create(any(BusinessConfig.class), anyMap())).thenReturn(failingAdapter);
			BusinessConfig distinctCfg = new BusinessConfig();
			distinctCfg.setDataAdapter("partner-api");
			BusinessConfigService distinctCfgSvc = mock(BusinessConfigService.class);
			when(distinctCfgSvc.get(DOMAIN)).thenReturn(distinctCfg);
			ReflectionTestUtils.setField(adminImpl, "dataRagConfig", new io.ontomato.dataengine.config.DataRagConfig());
			ReflectionTestUtils.setField(adminImpl, "dataAdapterRegistry", adapterRegistry);
			ReflectionTestUtils.setField(adminImpl, "businessConfigService", distinctCfgSvc);
			ReflectionTestUtils.setField(adminImpl, "jsonRuleDao", ruleDao);
			ReflectionTestUtils.setField(adminImpl, "adapterQueryContexts", contexts);

			DataAdapterUpstreamAuthException distinctError = assertThrows(
					DataAdapterUpstreamAuthException.class,
					() -> adminImpl.queryDistinctAttrValue("Order", "status", null, 10, perm, DOMAIN));
			assertEquals(Reason.CREDENTIAL_EXPIRED, distinctError.reason());
			assertNotNull(observedAdminCtx.get());
			assertEquals(InvocationKind.INTERACTIVE_USER, observedAdminCtx.get().invocationKind());
		}
	}

	@Test
	void generationOperationsPreservesOriginSessionAndParentGrantOnAuthoringActionTests() throws Exception {
		UserDetail alice = user(USER_ID, "alice_emp", DOMAIN);
		UserDataPermission perm = new UserDataPermission();
		perm.setFullData(true);
		String runId = UUID.randomUUID().toString();
		var owner = new io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner(USER_ID, DOMAIN);

		var agentStore = mock(io.ontomato.dataengine.service.agent.OntologyAgentStore.class);
		when(agentStore.one(contains("SELECT request,deadline"), eq(UUID.fromString(runId)))).thenReturn(
				JSONObject.of(
						"request", JSONObject.of("classNames", List.of("Order")),
						"deadline", Instant.now().plusSeconds(300).toString()));
		when(agentStore.transaction(any())).thenAnswer(inv -> {
			@SuppressWarnings("unchecked")
			var work = (java.util.function.Supplier<Object>) inv.getArgument(0);
			return work.get();
		});
		var ruleDao = mock(io.ontomato.dataengine.dao.JSONRuleDao.class);
		when(ruleDao.query(DOMAIN)).thenReturn(Map.of("classDef", List.of(Map.of(
				"className", "Order",
				"attrs", List.of(Map.of("name", "id", "primaryKey", true))))));
		var python = mock(io.ontomato.dataengine.service.PythonExecuteService.class);
		when(python.executeFiles(anyString(), anyList(), anyInt(), anyString(), any(), any()))
				.thenReturn(new PythonExecuteResult());
		var grants = mock(QueryGrantService.class);
		when(grants.issueAuthoringParent(any(), eq(runId), anyLong())).thenReturn("oq.authoring.sig");
		when(grants.issueAuthoringParent(any(), eq(runId), anyLong(), eq("jti-parent"))).thenReturn("oq.authoring-child.sig");
		var permSvc = mock(UserPermissionSvc.class);
		when(permSvc.getDataPermission(USER_ID, DOMAIN)).thenReturn(perm);

		var operations = new io.ontomato.dataengine.service.agent.GenerationOperations(
				agentStore, ruleDao, null, null, python, grants, permSvc, null, null);
		when(agentStore.one(contains("SELECT * FROM ontology_agent_runs"), eq(UUID.fromString(runId)))).thenReturn(
				JSONObject.of("session_id", UUID.randomUUID().toString(), "request", JSONObject.of()));
		when(agentStore.one(contains("SELECT * FROM ontology_generations"), eq(UUID.fromString(runId)))).thenReturn(
				JSONObject.of("kind", "action", "sandbox_id", "sb-1"));
		var actionAuth = mock(ActionAuthorization.class);
		ReflectionTestUtils.setField(operations, "actionAuthorization", actionAuth);

		// 1. Interactive originSessionToken survives GenerationOperations.external() into authoring parent grant.
		QueryAccessService.Access interactiveReq = new QueryAccessService.Access(alice, perm, null, null, null)
				.withOriginSessionToken("sess-author-1");
		Object interactiveWindow = ReflectionTestUtils.invokeMethod(
				operations, "external", runId, owner, "action", interactiveReq);
		JSONObject testBody = JSONObject.of("files", JSONArray.of(
				JSONObject.of("path", "main.py", "content", "# ontomato-python:2\nprint('ok')\n")));
		ReflectionTestUtils.invokeMethod(operations, "test", interactiveWindow, testBody);
		ArgumentCaptor<PythonAuthority> interactiveAuth = ArgumentCaptor.forClass(PythonAuthority.class);
		verify(grants).issueAuthoringParent(interactiveAuth.capture(), eq(runId), anyLong());
		assertEquals("sess-author-1", interactiveAuth.getValue().originSessionToken());

		// 2. Parent grant jti survives GenerationOperations.external() and is forwarded to issueAuthoringParent(..., parentJti).
		JSONObject parentGrant = JSONObject.of("jti", "jti-parent", "userId", USER_ID, "domainId", DOMAIN,
				"runId", runId, "expiresAt", Instant.now().plusSeconds(300).toEpochMilli());
		QueryAccessService.Access grantReq = new QueryAccessService.Access(
				alice, perm, parentGrant, "oq.parent.sig", Instant.now().plusSeconds(300).toEpochMilli());
		Object grantWindow = ReflectionTestUtils.invokeMethod(
				operations, "external", runId, owner, "action", grantReq);
		ReflectionTestUtils.invokeMethod(operations, "test", grantWindow, testBody);
		verify(grants).issueAuthoringParent(any(), eq(runId), anyLong(), eq("jti-parent"));
	}

	private static Action publishedActionWithTarget(String id, String targetClass, String keyParam) {
		Function fn = new Function();
		fn.setId("fn-" + id);
		fn.setDomainId(DOMAIN);
		fn.setOperation(Function.OPERATION_WRITE);
		fn.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint(1)")));
		fn.setFrozenWriteClasses(List.of(targetClass));
		Parameter param = new Parameter();
		param.setName(keyParam);
		param.setType(Parameter.TYPE_STRING);
		fn.setParameters(List.of(param));

		Action action = new Action();
		action.setId(id);
		action.setName(id);
		action.setStatus(Action.STATUS_PUBLISHED);
		action.setDomainId(DOMAIN);
		action.setFunction(fn);
		action.setTarget(new ActionTarget(targetClass, keyParam));
		return action;
	}
}
