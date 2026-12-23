package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.Field;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;

import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;

import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.core.LogEvent;
import org.apache.logging.log4j.core.Logger;
import org.apache.logging.log4j.core.appender.AbstractAppender;
import org.apache.logging.log4j.core.config.Property;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.util.UriComponentsBuilder;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.redirectedUrl;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.controller.sys.IdentityPluginRedirectController;
import org.springframework.mock.web.MockHttpServletRequest;

import io.ontomato.dataengine.controller.bean.LoginAuthVo;
import io.ontomato.dataengine.controller.sys.SSOController;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.UpstreamCredentialTarget;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamCredential;
import io.ontomato.dataengine.dataAdapter.UpstreamCredentialRequest;
import io.ontomato.dataengine.service.PythonAuthority;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.service.sys.bean.SSOSvcImpl;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.RoleSvcImpl;
import io.ontomato.dataengine.service.sys.impl.UserPermissionSvcImpl;

/**
 * 端到端验证：外部身份落地、内置账号硬封禁、账密插件回落以及单域/多域一次性票据兑换。
 */
class ExternalIdentityAndTicketFlowTest {

    @TempDir Path root;
    private static final ObjectMapper JSON = new ObjectMapper();

    @Test
    void resolverProtectsBuiltinsPreservesExistingProfileAndAutoProvisionsOnce() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));

        // superAdmin and built-in domain admin ("admin-a") are strictly forbidden.
        assertTrue(resolver.isBuiltinLoginCode("superAdmin"));
        assertTrue(resolver.isBuiltinLoginCode("admin-a"));
        assertFalse(resolver.isBuiltinLoginCode("alice"));

        IdentityPluginException superEx = assertThrows(IdentityPluginException.class, () -> resolver.resolve(
                "campus-cas", new VerifiedExternalIdentity("superAdmin", "SA", null, null, null, null),
                AuthPolicy.defaults()));
        assertEquals("BUILTIN_ACCOUNT_FORBIDDEN", superEx.errorCode());

        IdentityPluginException adminEx = assertThrows(IdentityPluginException.class, () -> resolver.resolve(
                "campus-cas", new VerifiedExternalIdentity("admin-a", "Admin A", null, null, null, null),
                AuthPolicy.defaults()));
        assertEquals("BUILTIN_ACCOUNT_FORBIDDEN", adminEx.errorCode());

        // Existing active account is reused without overwriting stored profile.
        var existingAlice = resolver.resolve(
                "campus-cas", new VerifiedExternalIdentity("alice", "New Name Ignored", "ignored@example.com", null, null, null),
                AuthPolicy.defaults());
        assertEquals("alice", existingAlice.getId());
        assertEquals("alice", f.userDao.getById("alice").getUserName());

        // Disabled account is rejected and never re-enabled.
        SysUser disabled = new SysUser();
        disabled.setId("disabled-u");
        disabled.setLoginCode("disabled-u");
        disabled.setUserName("Disabled");
        disabled.setLoginPasswd("");
        disabled.setActive(1);
        disabled.setEnable(0);
        f.userDao.insert(disabled);
        IdentityPluginException disEx = assertThrows(IdentityPluginException.class, () -> resolver.resolve(
                "campus-cas", new VerifiedExternalIdentity("disabled-u", null, null, null, null, null),
                new AuthPolicy(true, Set.of("A"), Set.of(), Set.of())));
        assertEquals("ACCOUNT_DISABLED", disEx.errorCode());
        assertEquals(0, f.userDao.getById("disabled-u").getEnable());

        // Unknown account fails when autoProvision=false.
        IdentityPluginException missingEx = assertThrows(IdentityPluginException.class, () -> resolver.resolve(
                "corp-ldap", new VerifiedExternalIdentity("newbie", "New User", null, null, null, null),
                AuthPolicy.defaults()));
        assertEquals("ACCOUNT_NOT_FOUND", missingEx.errorCode());

        // Unknown account is created once with empty local password when autoProvision=true.
        AuthPolicy provisionPolicy = new AuthPolicy(true, Set.of("A"), Set.of("role-a"), Set.of());
        var created = resolver.resolve(
                "corp-ldap", new VerifiedExternalIdentity("newbie", "New User", "n@example.com", null, null, null),
                provisionPolicy);
        assertEquals("newbie", created.getLoginCode());
        assertEquals("New User", created.getUserName());
        assertEquals("", f.userDao.getById(created.getId()).getLoginPasswd());
        assertEquals("plugin:corp-ldap", f.userDao.getById(created.getId()).getUserOrigin());
        assertEquals(1, memberships(f).domains(created.getId()).size());
    }

    @Test
    void passwordPluginRunsLocalFirstProtectsBuiltinsAndAuthenticatesExternalUser() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        // Add an external-only account (empty local password) in domain B.
        SysUser ext = new SysUser();
        ext.setId("ext-bob");
        ext.setLoginCode("ext-bob");
        ext.setUserName("Bob");
        ext.setLoginPasswd("");
        ext.setActive(1);
        ext.setEnable(1);
        f.userDao.insert(ext);
        memberships(f).add("ext-bob", "B", false);

        AtomicInteger pluginCalls = new AtomicInteger();
        IdentityPluginConfig pwdPlugin = config("corp-ldap", Capability.PASSWORD, AuthPolicy.defaults(),
                Map.of("passwordCalls", pluginCalls));
        IdentityPluginRegistry registry = load(pwdPlugin);
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));
        SSOSvcImpl sso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                registry, resolver, memberships(f));
        SSOController controller = new SSOController(props(f), sso, f.userSvc, permissions(f), null);

        // 1. Local account logs in without calling plugin.
        f.request(null, "/sso/doLogin");
        var localRes = controller.doLogin(encryptedAuth("alice", "pw", "A"), servlet(f)).getData();
        assertFalse(localRes.requiresDomainSelection());
        assertNotNull(localRes.tk());
        assertEquals(0, pluginCalls.get());

        // 2. Built-in domain admin with wrong password NEVER sends credentials to external plugin.
        assertThrows(RuntimeException.class, () -> controller.doLogin(encryptedAuth("admin-a", "wrong", "A"), servlet(f)));
        assertEquals(0, pluginCalls.get(), "Built-in domain admin password must never be forwarded to plugin");

        // 3. External user authenticates through password plugin and enters domain B.
        var extRes = controller.doLogin(encryptedAuth("ext-bob", "ldap-secret", "B"), servlet(f)).getData();
        assertFalse(extRes.requiresDomainSelection());
        assertEquals("ext-bob", extRes.user().getId());
        assertEquals("B", extRes.user().getDomainId());
        assertNotNull(extRes.tk());
        assertEquals(1, pluginCalls.get());

        // 4. Password plugin with allowedDomains=["B"] refuses domain A even when user belongs to both A and B.
        memberships(f).add("ext-bob", "A", false);
        IdentityPluginConfig restrictedPwdPlugin = config("corp-ldap", Capability.PASSWORD,
                new AuthPolicy(false, Set.of(), Set.of(), Set.of("B")), Map.of());
        IdentityPluginRegistry restrictedRegistry = load(restrictedPwdPlugin);
        SSOSvcImpl restrictedSso = new SSOSvcImpl(f.userSvc, permissions(f), props(f),
                restrictedRegistry, resolver, memberships(f));
        SSOController restrictedController = new SSOController(props(f), restrictedSso, f.userSvc, permissions(f), null);
        assertThrows(RuntimeException.class,
                () -> restrictedController.doLogin(encryptedAuth("ext-bob", "ldap-secret", "A"), servlet(f)));
        var autoSingleAllowed = restrictedController.doLogin(encryptedAuth("ext-bob", "ldap-secret", null), servlet(f)).getData();
        assertFalse(autoSingleAllowed.requiresDomainSelection());
        assertEquals("B", autoSingleAllowed.user().getDomainId());
        registry.close();
        restrictedRegistry.close();
    }

    @Test
    void browserRedirectFlowUsesTheInstalledJarAndConsumesEveryTicketOnce() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        AtomicInteger callbacks = new AtomicInteger();
        var alpha = config("example-login", Capability.REDIRECT, AuthPolicy.defaults(),
                Map.of("redirectCalls", callbacks));
        var beta = config("other-login", Capability.REDIRECT, AuthPolicy.defaults(), Map.of());

        try (var registry = load(alpha, beta)) {
            var service = sso(f, registry);
            var sso = new SSOController(props(f), service, f.userSvc, permissions(f), registry);
            Clock clock = mock(Clock.class);
            Instant now = Instant.parse("2026-01-01T00:00:00Z");
            when(clock.instant()).thenReturn(now);
            var redirect = new IdentityPluginRedirectController(registry, service, clock,
                    "https://platform.example.com", "192.0.2.10");
            MockMvc mvc = MockMvcBuilders.standaloneSetup(redirect, sso).build();
            f.request(null, "/sso/identity-plugins/example-login/login");
            var provider = sso.providers().getBody().getData().redirectProviders().getFirst();
            assertEquals("/workbench/api/data-query/sso/identity-plugins/example-login/login", provider.entryUrl());

            var filter = f.loginFilter("svc-token");
            List<String> excludes = readField(filter, "excludeList");
            assertTrue(excludes.contains("/sso/identity-plugins/*/login"));
            assertTrue(excludes.contains("/sso/identity-plugins/*/callback"));
            assertFalse(excludes.contains("/internal/identity-plugins/*/assertions"));

            String path = "/sso/identity-plugins/example-login/callback";
            var single = begin(mvc);
            var other = begin(mvc);

            assertInvalidFlow(mvc.perform(get(path)), path);
            assertInvalidFlow(mvc.perform(callback(path, other.cookie(), single.flow(), single.state(), "denied", "only-b")), path);
            String otherPath = "/sso/identity-plugins/other-login/callback";
            assertInvalidFlow(mvc.perform(callback(otherPath, single.cookie(), single.flow(),
                    single.state(), "denied", "only-b")), otherPath);
            assertInvalidFlow(mvc.perform(callback(path, single.cookie(), "wrong-flow",
                    single.state(), "denied", "only-b")), path);
            assertEquals(0, callbacks.get());

            var valid = begin(mvc);
            Cookie ticket = complete(mvc, path, valid, "one-use", "only-b");
            assertInvalidFlow(mvc.perform(callback(path, valid.cookie(), valid.flow(), valid.state(), "new-proof", "only-b")), path);
            mvc.perform(post("/sso/verifyTicket").contentType("application/json")
                    .content(JSON.writeValueAsString(Map.of("ticket", ticket.getValue())))).andExpect(status().isUnauthorized());
            var redeemed = redeem(mvc, ticket);
            assertFalse(redeemed.get("requiresDomainSelection").asBoolean());
            assertEquals("B", redeemed.at("/user/domainId").asText());
            mvc.perform(post("/sso/verifyTicket").cookie(ticket).contentType("application/json")
                    .content("{}")).andExpect(status().isUnauthorized());

            var wrongStateAttempt = begin(mvc);
            var wrongState = mvc.perform(callback(path, wrongStateAttempt.cookie(), wrongStateAttempt.flow(),
                    "wrong-state", "proof", "alice"))
                    .andExpect(status().isFound()).andReturn().getResponse().getHeader("Location");
            assertTrue(wrongState.contains("errorCode=AUTH_FAILED"));
            var replay = begin(mvc);
            var replayResult = mvc.perform(callback(path, replay.cookie(), replay.flow(), replay.state(), "one-use", "alice"))
                    .andExpect(status().isFound()).andReturn().getResponse().getHeader("Location");
            assertTrue(replayResult.contains("errorCode=AUTH_FAILED"));

            Cookie domainTicket = complete(mvc, path, begin(mvc), "multi-use", "alice");
            var choices = redeem(mvc, domainTicket);
            assertTrue(choices.get("requiresDomainSelection").asBoolean());
            var chosen = redeem(mvc, choices.get("selectionTicket").asText(), "A");
            assertEquals("A", chosen.at("/user/domainId").asText());

            var expired = begin(mvc);
            when(clock.instant()).thenReturn(now.plusSeconds(600));
            int previousCallbacks = callbacks.get();
            assertInvalidFlow(mvc.perform(callback(path, expired.cookie(), expired.flow(), expired.state(),
                    "expired-proof", "only-b")), path);
            assertEquals(previousCallbacks, callbacks.get());
        }
    }

    @Test
    void busyPasswordPluginDoesNotUseALocalLoginSlot() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        var entered = new CountDownLatch(32);
        var gate = new CountDownLatch(1);
        var config = config("blocked-password", Capability.PASSWORD, AuthPolicy.defaults(),
                Map.of("entered", entered, "callGate", gate));
        try (var registry = load(config); var calls = Executors.newVirtualThreadPerTaskExecutor()) {
            var waits = new ArrayList<java.util.concurrent.Future<?>>();
            for (int slot = 0; slot < 32; slot++) {
                waits.add(calls.submit(() -> registry.verifyPassword(config.id(), "alice", "test")));
            }
            try {
                assertTrue(entered.await(3, TimeUnit.SECONDS));
                var failure = assertThrows(IdentityPluginException.class,
                        () -> registry.verifyPassword(config.id(), "alice", "test"));
                assertEquals("PLUGIN_BUSY", failure.errorCode());
                var service = sso(f, registry);
                f.request(null, "/sso/doLogin");
                var local = encryptedAuth("alice", "pw", "A");
                assertEquals("alice", service.doLogin(local.getLoginCode(), local.getPassword(), "A").getId());
            } finally {
                gate.countDown();
            }
            for (var wait : waits) {
                wait.get(3, TimeUnit.SECONDS);
            }
        }
    }

    @Test
    void loginEndpointsNeverLeakPluginExceptionReasonWhileLoggingDetailsOnServer() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        SysUser ext = new SysUser();
        ext.setId("ext-bob");
        ext.setLoginCode("ext-bob");
        ext.setUserName("Bob");
        ext.setLoginPasswd("");
        ext.setActive(1);
        ext.setEnable(1);
        f.userDao.insert(ext);
        memberships(f).add("ext-bob", "B", false);

        String passwordDetail = "LDAP bind failed at directory.internal.example:636 err=49";
        String beginDetail = "OAuth authorize endpoint rejected corpId=corp-internal-1";
        String callbackDetail = "IdP token exchange failed: errcode=40029 invalid code";
        Supplier<RuntimeException> pwdErr = () -> new IllegalStateException(passwordDetail);
        Supplier<RuntimeException> beginErr = () -> new IllegalStateException(beginDetail);
        Supplier<RuntimeException> completeErr = () -> new IllegalStateException(callbackDetail);

        var pwdPlugin = config("failing-ldap", Capability.PASSWORD, AuthPolicy.defaults(),
                Map.of("passwordFailure", pwdErr));
        var beginFailPlugin = config("failing-begin", Capability.REDIRECT, AuthPolicy.defaults(),
                Map.of("beginLoginFailure", beginErr));
        var callbackFailPlugin = config("failing-callback", Capability.REDIRECT, AuthPolicy.defaults(),
                Map.of("completeLoginFailure", completeErr));

        List<String> logged = new CopyOnWriteArrayList<>();
        Logger rootLogger = (Logger) LogManager.getRootLogger();
        String runtimeLoggerName = IdentityPluginRuntime.class.getName();
        AbstractAppender appender = new AbstractAppender("test-login-no-leak", null, null, true, Property.EMPTY_ARRAY) {
            @Override
            public void append(LogEvent event) {
                if (runtimeLoggerName.equals(event.getLoggerName())) {
                    logged.add(event.getMessage().getFormattedMessage());
                }
            }
        };
        appender.start();
        rootLogger.addAppender(appender);

        try (var registry = load(pwdPlugin, beginFailPlugin, callbackFailPlugin)) {
            var service = sso(f, registry);
            var ssoController = new SSOController(props(f), service, f.userSvc, permissions(f), registry);
            var clock = mock(Clock.class);
            when(clock.instant()).thenReturn(Instant.parse("2026-12-04T00:00:00Z"));
            var redirectController = new IdentityPluginRedirectController(
                    registry, service, clock, "https://platform.example.com", "192.0.2.10");
            MockMvc mvc = MockMvcBuilders.standaloneSetup(redirectController, ssoController)
                    .setControllerAdvice(new BaseControllerAdvice())
                    .build();

            // 1. Password login failure returns generic 502 without plugin detail or exception class.
            f.request(null, "/sso/doLogin");
            var loginBody = JSON.writeValueAsString(encryptedAuth("ext-bob", "wrong-or-valid", "B"));
            var doLoginResp = mvc.perform(post("/sso/doLogin")
                    .contentType("application/json")
                    .content(loginBody))
                    .andExpect(status().isBadGateway())
                    .andReturn().getResponse();
            String doLoginJson = doLoginResp.getContentAsString();
            assertFalse(doLoginJson.contains(passwordDetail), doLoginJson);
            assertFalse(doLoginJson.contains("IllegalStateException"), doLoginJson);
            assertFalse(doLoginJson.contains("failing-ldap"), doLoginJson);
            assertEquals(IdentityPluginRuntime.PUBLIC_UNAVAILABLE_MESSAGE,
                    JSON.readTree(doLoginJson).get("message").asText());

            // 2. Redirect login initiation failure returns generic 502 without plugin detail or exception class.
            var beginResp = mvc.perform(get("/sso/identity-plugins/failing-begin/login"))
                    .andExpect(status().isBadGateway())
                    .andReturn().getResponse();
            String beginJson = beginResp.getContentAsString();
            assertFalse(beginJson.contains(beginDetail), beginJson);
            assertFalse(beginJson.contains("IllegalStateException"), beginJson);
            assertFalse(beginJson.contains("failing-begin"), beginJson);
            assertEquals(IdentityPluginRuntime.PUBLIC_UNAVAILABLE_MESSAGE,
                    JSON.readTree(beginJson).get("message").asText());

            // 3. Redirect callback failure redirects with only errorCode and zero plugin text.
            var startResp = mvc.perform(get("/sso/identity-plugins/failing-callback/login"))
                    .andExpect(status().isFound())
                    .andReturn().getResponse();
            String setCookie = startResp.getHeader("Set-Cookie");
            String[] cookiePair = setCookie.split(";", 2)[0].split("=", 2);
            var params = UriComponentsBuilder.fromUriString(startResp.getHeader("Location")).build().getQueryParams();
            var callbackResp = mvc.perform(get("/sso/identity-plugins/failing-callback/callback")
                    .cookie(new Cookie(cookiePair[0], cookiePair[1]))
                    .param("flow", params.getFirst("flow"))
                    .param("state", params.getFirst("state"))
                    .param("proof", "p1")
                    .param("user", "ext-bob"))
                    .andExpect(status().isFound())
                    .andReturn().getResponse();
            String location = callbackResp.getHeader("Location");
            assertEquals("/workbench/#/auth/callback?errorCode=PLUGIN_CALL_FAILED", location);
            assertFalse(location.contains(callbackDetail), location);
            assertFalse(location.contains("IllegalStateException"), location);
            assertTrue(callbackResp.getContentAsString().isEmpty());

            // 4. All three detailed failure reasons were recorded in data-engine server logs.
            assertTrue(logged.contains("Identity plugin [failing-ldap] verifyPassword failed (IllegalStateException): " + passwordDetail),
                    "Missing password failure log: " + logged);
            assertTrue(logged.contains("Identity plugin [failing-begin] beginLogin failed (IllegalStateException): " + beginDetail),
                    "Missing beginLogin failure log: " + logged);
            assertTrue(logged.contains("Identity plugin [failing-callback] completeLogin failed (IllegalStateException): " + callbackDetail),
                    "Missing completeLogin failure log: " + logged);
        } finally {
            rootLogger.removeAppender(appender);
            appender.stop();
        }
    }

    private static void assertInvalidFlow(ResultActions result, String path) throws Exception {
        String cookie = result.andExpect(status().isFound())
                .andExpect(redirectedUrl("/workbench/#/auth/callback?errorCode=INVALID_LOGIN_FLOW"))
                .andReturn().getResponse().getHeader("Set-Cookie");
        assertNotNull(cookie);
        assertTrue(cookie.contains("Max-Age=0"));
        assertTrue(cookie.contains("Path=/workbench/api/data-query" + path));
    }

    private record Started(Cookie cookie, String flow, String state) {}

    private static Started begin(MockMvc mvc) throws Exception {
        var response = mvc.perform(get("/sso/identity-plugins/example-login/login")
                .header("User-Agent", "Mozilla/5.0 wxwork/4.1.0")
                .param("redirect", "/workbench/#/workspace")).andExpect(status().isFound()).andReturn().getResponse();
        var header = response.getHeader("Set-Cookie");
        assertTrue(header.contains("Path=/workbench/api/data-query/sso/identity-plugins/example-login/callback"));
        assertTrue(header.contains("HttpOnly"));
        assertTrue(header.contains("Secure"));
        assertTrue(header.contains("SameSite=Lax"));
        var cookie = header.split(";", 2)[0].split("=", 2);
        var query = UriComponentsBuilder.fromUriString(response.getHeader("Location")).build().getQueryParams();
        String flow = query.getFirst("flow");
        assertNotNull(flow);
        assertTrue(flow.matches("^[0-9a-f]{32}$"), "flowId must be 32-char lowercase hex: " + flow);
        assertEquals("Mozilla/5.0 wxwork/4.1.0",
                java.net.URLDecoder.decode(query.getFirst("ua"), java.nio.charset.StandardCharsets.UTF_8));
        return new Started(new Cookie(cookie[0], cookie[1]), flow, query.getFirst("state"));
    }

    private static org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder callback(
            String path, Cookie cookie, String flow, String state, String proof, String account) {
        return get(path).cookie(cookie).param("flow", flow).param("state", state).param("proof", proof)
                .param("user", account);
    }

    private static Cookie complete(MockMvc mvc, String path, Started started, String proof, String account)
            throws Exception {
        var response = mvc.perform(callback(path, started.cookie(), started.flow(), started.state(), proof, account))
                .andExpect(status().isFound()).andReturn().getResponse();
        String target = response.getHeader("Location");
        assertTrue(target.startsWith("/workbench/#/auth/callback?redirect="), target);
        assertFalse(target.contains("ticket="));
        Cookie cookie = response.getCookie("ontomato_login_handoff");
        assertNotNull(cookie);
        assertTrue(cookie.isHttpOnly() && cookie.getSecure());
        assertEquals("/workbench/api/data-query/sso/verifyTicket", cookie.getPath());
        return cookie;
    }

    private static com.fasterxml.jackson.databind.JsonNode redeem(MockMvc mvc, Cookie cookie) throws Exception {
        var response = mvc.perform(post("/sso/verifyTicket").cookie(cookie).contentType("application/json")
                .content("{}")).andExpect(status().isOk()).andReturn().getResponse();
        return JSON.readTree(response.getContentAsString()).get("data");
    }

    private static com.fasterxml.jackson.databind.JsonNode redeem(MockMvc mvc, String ticket, String domain)
            throws Exception {
        var body = domain == null ? Map.of("ticket", ticket) : Map.of("ticket", ticket, "domainId", domain);
        var response = mvc.perform(post("/sso/verifyTicket").contentType("application/json")
                .content(JSON.writeValueAsString(body))).andExpect(status().isOk()).andReturn().getResponse();
        return JSON.readTree(response.getContentAsString()).get("data");
    }

    private IdentityPluginRegistry load(IdentityPluginConfig... configs) throws Exception {
        for (var config : configs) {
            IdentityPluginTestJar.install(root, config.id(), 1, IdentityPluginTestJar.Provider.class);
        }
        return new IdentityPluginRegistry(List.of(configs), root, "/workbench");
    }

    private static IdentityPluginConfig config(String id, Capability capability, AuthPolicy policy,
            Map<String, Object> settings) {
        return new IdentityPluginConfig(id, true, 0, Set.of(capability), Timeouts.defaults(), policy,
                DirectoryPolicy.defaults(), settings);
    }

    private static SSOSvcImpl sso(DomainIdentityContractTest.Fixture f, IdentityPluginRegistry registry) {
        return new SSOSvcImpl(f.userSvc, permissions(f), props(f), registry,
                new ExternalIdentityResolver(f.userDao, memberDao(f), memberships(f), roleSvc(f)), memberships(f));
    }

    @Test
    void redirectTicketSupportsSingleDomainMultiDomainSelectionAndOneTimeConsumption() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        var casAll = config("campus-cas", Capability.REDIRECT, AuthPolicy.defaults(), Map.of());
        var casOnlyA = config("cas-only-a", Capability.REDIRECT,
                new AuthPolicy(false, Set.of(), Set.of(), Set.of("A")), Map.of());
        IdentityPluginRegistry registry = load(casAll, casOnlyA);
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));
        SSOSvcImpl sso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                registry, resolver, memberships(f));
        SSOController controller = new SSOController(props(f), sso, f.userSvc, permissions(f), null);

        // 1. Single-domain user ("only-b") gets direct SESSION ticket.
        f.request(null, "/sso/verifyTicket");
        var singleIssued = sso.issuePluginLoginTicket(
                new VerifiedExternalIdentity("only-b", null, null, null, null, null), "campus-cas", null);
        assertFalse(singleIssued.requiresDomainSelection());

        var redeemed = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, singleIssued.ticket(), null), servlet(f));
        assertEquals(200, redeemed.getStatusCode().value());
        assertFalse(redeemed.getBody().getData().requiresDomainSelection());
        assertEquals("only-b", redeemed.getBody().getData().user().getId());
        assertEquals("B", redeemed.getBody().getData().user().getDomainId());
        assertNotNull(redeemed.getBody().getData().tk());

        // Reusing the same one-time ticket fails with 401.
        assertEquals(401, controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, singleIssued.ticket(), null), servlet(f))
                .getStatusCode().value());

        // 2. Multi-domain user ("alice" in A and B) gets DOMAIN_SELECTION ticket.
        var multiIssued = sso.issuePluginLoginTicket(
                new VerifiedExternalIdentity("alice", null, null, null, null, null), "campus-cas", null);
        assertTrue(multiIssued.requiresDomainSelection());

        var step1 = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, multiIssued.ticket(), null), servlet(f));
        assertEquals(200, step1.getStatusCode().value());
        assertTrue(step1.getBody().getData().requiresDomainSelection());
        assertEquals(2, step1.getBody().getData().domains().size());
        String selectionTicket = step1.getBody().getData().selectionTicket();
        assertNotNull(selectionTicket);
        assertNotEquals(multiIssued.ticket(), selectionTicket);

        // Old ticket is already consumed.
        assertEquals(401, controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, multiIssued.ticket(), "A"), servlet(f))
                .getStatusCode().value());

        // Step 2 with chosen domain "B" signs in.
        var step2 = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, selectionTicket, "B"), servlet(f));
        assertEquals(200, step2.getStatusCode().value());
        assertFalse(step2.getBody().getData().requiresDomainSelection());
        assertEquals("alice", step2.getBody().getData().user().getId());
        assertEquals("B", step2.getBody().getData().user().getDomainId());
        assertNotNull(step2.getBody().getData().tk());

        // 3. Plugin with allowedDomains=["A"] restricts alice directly to domain A and rejects domainHint="B".
        var restricted = sso.issuePluginLoginTicket(
                new VerifiedExternalIdentity("alice", null, null, null, null, null), "cas-only-a", null);
        assertFalse(restricted.requiresDomainSelection());
        var restrictedRedeem = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, restricted.ticket(), null), servlet(f));
        assertEquals("A", restrictedRedeem.getBody().getData().user().getDomainId());

        IdentityPluginException wrongDomain = assertThrows(IdentityPluginException.class,
                () -> sso.issuePluginLoginTicket(
                        new VerifiedExternalIdentity("alice", null, null, null, null, null), "cas-only-a", "B"));
        assertEquals("DOMAIN_NOT_AUTHORIZED", wrongDomain.errorCode());

        // 4. Agent execution header is still blocked by CredentialDelivery.requireHuman on verifyTicket.
        MockHttpServletRequest agentReq = new MockHttpServletRequest("POST", "/sso/verifyTicket");
        agentReq.addHeader("X-Ontomato-Agent-Execution", "run-1");
        assertThrows(org.springframework.web.server.ResponseStatusException.class,
                () -> controller.verifyTicket(new SSOController.TokenParam(null, null, null, "any", null), agentReq));
        registry.close();
    }

    @Test
    void upstreamCredentialsSurviveMultiDomainSelectionNeverEnterPersistentSessionsOrGrantsAndClearOnLogout() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        IdentityPluginConfig partnerSso = new IdentityPluginConfig(
                "partner-sso", true, 0, Set.of(Capability.REDIRECT), Timeouts.defaults(),
                AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of(),
                List.of(new UpstreamCredentialTarget(
                        "partner-ontology",
                        Set.of("partner-api"),
                        Set.of("https://ontology.partner.example/api"))));
        IdentityPluginRegistry registry = load(partnerSso);
        UpstreamCredentialStore credentialStore = new UpstreamCredentialStore(registry);
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));
        SSOSvcImpl sso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                registry, resolver, memberships(f), credentialStore);
        SSOController controller = new SSOController(props(f), sso, f.userSvc, permissions(f), null);

        String secretToken = "upstream-secret-token-for-alice";
        UpstreamCredentialRequest req = new UpstreamCredentialRequest(
                "partner-ontology", java.net.URI.create("https://ontology.partner.example/api/query"));

        f.request(null, "/sso/verifyTicket");
        var issued = sso.issuePluginLoginTicket(
                new VerifiedExternalIdentity("alice", null, null, null, null, null),
                "partner-sso",
                null,
                List.of(new UpstreamCredential("partner-ontology", secretToken, Instant.now().plusSeconds(600))));
        assertTrue(issued.requiresDomainSelection());

        // LoginTicketStore / SaTokenDao must NOT persist upstream secret material anywhere.
        assertNoSecretInSaTokenStore(secretToken);

        // Step 1: redeem without domainId -> issues continuation selectionTicket and transfers credential.
        var step1 = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, issued.ticket(), null), servlet(f));
        assertEquals(200, step1.getStatusCode().value());
        String selectionTicket = step1.getBody().getData().selectionTicket();
        assertNoSecretInSaTokenStore(secretToken);

        // Step 2: pick domain "B" -> activates session-bound credential in memory only.
        var step2 = controller.verifyTicket(
                new SSOController.TokenParam(null, null, null, selectionTicket, "B"), servlet(f));
        assertEquals(200, step2.getStatusCode().value());
        String sessionToken = step2.getBody().getData().tk();
        assertNotNull(sessionToken);

        var tokenSession = cn.dev33.satoken.stp.StpUtil.stpLogic.getTokenSessionByToken(sessionToken, false);
        assertNotNull(tokenSession);
        assertFalse(tokenSession.getDataMap().toString().contains(secretToken));
        assertNoSecretInSaTokenStore(secretToken);

        // Resolve via active interactive session succeeds.
        DataAdapterUpstreamCredential resolved = credentialStore
                .resolveForSession(sessionToken, "alice", "B", "partner-api", req)
                .orElseThrow();
        assertEquals(secretToken, resolved.token());

        // Issue QueryGrant (same user) and child grant: JWT payload carries ZERO upstream secrets,
        // while server-side store traces both grants to the originating session.
        var jdbc = mock(org.springframework.jdbc.core.JdbcTemplate.class);
        when(jdbc.queryForObject(org.mockito.ArgumentMatchers.contains("id=? AND run_id=?"),
                org.mockito.ArgumentMatchers.eq(Integer.class),
                org.mockito.ArgumentMatchers.anyString(), org.mockito.ArgumentMatchers.anyString(),
                org.mockito.ArgumentMatchers.anyString(), org.mockito.ArgumentMatchers.anyLong())).thenReturn(1);
        when(jdbc.queryForObject(org.mockito.ArgumentMatchers.contains("WHERE id=? AND domain_id=?"),
                org.mockito.ArgumentMatchers.eq(Integer.class),
                org.mockito.ArgumentMatchers.anyString(), org.mockito.ArgumentMatchers.anyString(),
                org.mockito.ArgumentMatchers.anyLong())).thenReturn(1);
        QueryGrantService grants = new QueryGrantService(
                jdbc, "test-signing-key", new WorkbenchServiceAuthentication("internal"), credentialStore);

        long deadline = System.currentTimeMillis() + 120_000;
        var access = new QueryAccessService.Access(
                step2.getBody().getData().user(), new UserDataPermission(), null, null, deadline)
                .withOriginSessionToken(sessionToken);
        String parentGrant = grants.issueForTarget(
                "retrieval-exploration", "run-parent", deadline, access, new com.alibaba.fastjson2.JSONObject());
        String decodedParent = new String(
                java.util.Base64.getUrlDecoder().decode(parentGrant.split("\\.")[1]),
                java.nio.charset.StandardCharsets.UTF_8);
        assertFalse(decodedParent.contains(secretToken));
        assertFalse(decodedParent.contains(sessionToken));

        String parentJti = grants.verify(parentGrant, "run-parent").getString("jti");
        assertEquals(secretToken, credentialStore.resolveForGrant(parentJti, "alice", "B", "partner-api", req).orElseThrow().token());

        var authoringAuthority = PythonAuthority.exploration("alice", "B").withOriginSessionToken(sessionToken);
        String authoringParent = grants.issueAuthoringParent(authoringAuthority, "run-auth-parent", deadline);
        var childAuthority = PythonAuthority.exploration("alice", "B")
                .withParent(new PythonAuthority.ParentGrant(authoringParent, "run-auth-parent", deadline));
        String childGrant = grants.issueExecution(childAuthority, "run-child", deadline);
        String childJti = grants.verify(childGrant, "run-child").getString("jti");
        assertEquals(secretToken, credentialStore.resolveForGrant(childJti, "alice", "B", "partner-api", req).orElseThrow().token());

        // Independent execution user grant does NOT inherit Alice's interactive session.
        var delegatedOther = new QueryAccessService.Access(
                new QueryAccessService.GrantUser("only-b", "B"), new UserDataPermission(), null, null, deadline)
                .withOriginSessionToken(sessionToken)
                .withExecution("only-b", "alice");
        String otherGrant = grants.issueForTarget(
                "retrieval-exploration", "run-other", deadline, delegatedOther,
                com.alibaba.fastjson2.JSONObject.of("executionUserId", "only-b", "initiatorUserId", "alice"));
        String otherJti = grants.verify(otherGrant, "run-other").getString("jti");
        assertTrue(credentialStore.resolveForGrant(otherJti, "only-b", "B", "partner-api", req).isEmpty());

        // Logout immediately clears session credentials and all derived grants.
        f.request(sessionToken, "/sso/logout");
        sso.logout();
        assertTrue(credentialStore.resolveForSession(sessionToken, "alice", "B", "partner-api", req).isEmpty());
        assertTrue(credentialStore.resolveForGrant(parentJti, "alice", "B", "partner-api", req).isEmpty());
        assertTrue(credentialStore.resolveForGrant(childJti, "alice", "B", "partner-api", req).isEmpty());

        registry.close();
    }

    private static void assertNoSecretInSaTokenStore(String secretToken) {
        var dao = cn.dev33.satoken.SaManager.getSaTokenDao();
        for (String key : dao.searchData("", "", 0, -1, false)) {
            assertFalse(key.contains(secretToken), "Secret leaked in SaTokenDao key");
            Object obj = dao.getObject(key);
            if (obj instanceof cn.dev33.satoken.session.SaSession session) {
                assertFalse(session.getDataMap().toString().contains(secretToken), "Secret leaked in SaSession");
            } else if (obj != null) {
                assertFalse(obj.toString().contains(secretToken), "Secret leaked in SaTokenDao value");
            }
        }
    }

    private static LoginAuthVo encryptedAuth(String loginCode, String password, String domainId) {
        LoginAuthVo vo = new LoginAuthVo();
        vo.setLoginCode(UserEncryptUtil.encrypt(loginCode));
        vo.setPassword(UserEncryptUtil.encrypt(password));
        vo.setDomainId(domainId);
        return vo;
    }

    private static SysDomainMembershipDao memberDao(DomainIdentityContractTest.Fixture f) {
        return readField(f, "memberDao");
    }

    private static DomainMembershipSvc memberships(DomainIdentityContractTest.Fixture f) {
        return readField(f, "memberships");
    }

    private static RoleSvcImpl roleSvc(DomainIdentityContractTest.Fixture f) {
        return readField(f, "roleSvc");
    }

    private static SSOProps props(DomainIdentityContractTest.Fixture f) {
        return readField(f, "props");
    }

    private static UserPermissionSvcImpl permissions(DomainIdentityContractTest.Fixture f) {
        return readField(f, "permissions");
    }

    private static HttpServletRequest servlet(DomainIdentityContractTest.Fixture f) {
        return readField(f, "servlet");
    }

    @SuppressWarnings("unchecked")
    private static <T> T readField(Object target, String name) {
        try {
            Field field = target.getClass().getDeclaredField(name);
            field.setAccessible(true);
            return (T) field.get(target);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }
}
