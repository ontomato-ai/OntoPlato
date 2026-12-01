package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.Field;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

import jakarta.servlet.http.HttpServletRequest;

import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

import io.ontomato.dataengine.controller.bean.LoginAuthVo;
import io.ontomato.dataengine.controller.sys.SSOController;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.VerifiedExternalIdentity;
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

    private static final String SECRET = "0123456789abcdef0123456789abcdef";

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

        IdentityPluginConfig pwdPlugin = new IdentityPluginConfig(
                "corp-ldap", true, "http://ldap:8090", SECRET, 10,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(pwdPlugin), "");
        AtomicInteger pluginCalls = new AtomicInteger();
        IdentityPluginHttpClient stubHttp = new IdentityPluginHttpClient(new IdentityPluginSigner()) {
            @Override
            protected HttpResponse<String> send(HttpRequest request, Duration timeout, String pluginId, String path) {
                pluginCalls.incrementAndGet();
                return IdentityPluginRegistryAndSignerTest.fakeResponse(200, """
                        {"contractVersion":"v1","authenticated":true,"identity":{"loginCode":"ext-bob","userName":"Bob"}}
                        """);
            }
        };
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));
        SSOSvcImpl sso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                registry, stubHttp, resolver, memberships(f));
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
        IdentityPluginConfig restrictedPwdPlugin = new IdentityPluginConfig(
                "corp-ldap", true, "http://ldap:8090", SECRET, 10,
                Set.of(Capability.PASSWORD), Timeouts.defaults(),
                new AuthPolicy(false, Set.of(), Set.of(), Set.of("B")), DirectoryPolicy.defaults());
        SSOSvcImpl restrictedSso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                new IdentityPluginRegistry(List.of(restrictedPwdPlugin), ""), stubHttp, resolver, memberships(f));
        SSOController restrictedController = new SSOController(props(f), restrictedSso, f.userSvc, permissions(f), null);
        assertThrows(RuntimeException.class,
                () -> restrictedController.doLogin(encryptedAuth("ext-bob", "ldap-secret", "A"), servlet(f)));
        var autoSingleAllowed = restrictedController.doLogin(encryptedAuth("ext-bob", "ldap-secret", null), servlet(f)).getData();
        assertFalse(autoSingleAllowed.requiresDomainSelection());
        assertEquals("B", autoSingleAllowed.user().getDomainId());
    }

    @Test
    void providersEndpointReturnsPublicMetadataOnlyAndBaseFilterAllowsInternalPluginEndpoints() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        IdentityPluginConfig pwd = new IdentityPluginConfig(
                "corp-ldap", true, "http://ldap:8090", SECRET, 10,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig cas = new IdentityPluginConfig(
                "campus-cas", true, "http://cas:8091", SECRET, 20,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(pwd, cas), "/wenshu");
        IdentityPluginHttpClient stubHttp = new IdentityPluginHttpClient(new IdentityPluginSigner()) {
            @Override
            protected HttpResponse<String> send(HttpRequest request, Duration timeout, String pluginId, String path) {
                if ("corp-ldap".equals(pluginId)) {
                    return IdentityPluginRegistryAndSignerTest.fakeResponse(200, """
                            {"contractVersion":"v1","pluginVersion":"1.0.0","id":"corp-ldap","displayName":{"zh-CN":"企业 LDAP","en-US":"Corp LDAP"},"capabilities":["password"]}
                            """);
                }
                return IdentityPluginRegistryAndSignerTest.fakeResponse(200, """
                        {
                          "contractVersion":"v1","pluginVersion":"1.0.0","id":"campus-cas",
                          "displayName":{"zh-CN":"校园 CAS","en-US":"Campus CAS"},
                          "capabilities":["redirect"],
                          "redirect":{"entryPath":"/login","buttonLabel":{"zh-CN":"校园统一认证","en-US":"Campus SSO"}}
                        }
                        """);
            }
        };
        IdentityPluginManifestCache cache = new IdentityPluginManifestCache(registry, stubHttp);
        cache.refreshAll();
        SSOController controller = new SSOController(props(f), null, f.userSvc, permissions(f), cache);

        var resp = controller.providers();
        assertEquals(200, resp.getStatusCode().value());
        var view = resp.getBody().getData();
        assertTrue(view.hasPasswordPlugin());
        assertEquals(1, view.redirectProviders().size());
        assertEquals("campus-cas", view.redirectProviders().getFirst().id());
        assertEquals("/wenshu/identity-plugins/campus-cas/login", view.redirectProviders().getFirst().entryUrl());
        assertEquals("校园统一认证", view.redirectProviders().getFirst().buttonLabel().get("zh-CN"));

        // Verify SaServletFilter excludes internal plugin endpoints from user session auth.
        var filter = f.loginFilter("svc-token");
        List<String> excludes = readField(filter, "excludeList");
        assertTrue(excludes.contains("/internal/identity-plugins/route"));
        assertTrue(excludes.contains("/internal/identity-plugins/*/assertions"));
    }

    @Test
    void redirectTicketSupportsSingleDomainMultiDomainSelectionAndOneTimeConsumption() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        IdentityPluginConfig casAll = new IdentityPluginConfig(
                "campus-cas", true, "http://cas:8091", SECRET, 10,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig casOnlyA = new IdentityPluginConfig(
                "cas-only-a", true, "http://cas-a:8092", SECRET, 20,
                Set.of(Capability.REDIRECT), Timeouts.defaults(),
                new AuthPolicy(false, Set.of(), Set.of(), Set.of("A")), DirectoryPolicy.defaults());

        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(casAll, casOnlyA), "");
        ExternalIdentityResolver resolver = new ExternalIdentityResolver(
                f.userDao, memberDao(f), memberships(f), roleSvc(f));
        SSOSvcImpl sso = new SSOSvcImpl(
                f.userSvc, permissions(f), props(f),
                registry, null, resolver, memberships(f));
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
