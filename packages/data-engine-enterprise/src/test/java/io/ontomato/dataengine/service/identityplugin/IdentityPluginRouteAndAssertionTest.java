package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;

import io.ontomato.dataengine.controller.sys.IdentityPluginAssertionController;
import io.ontomato.dataengine.controller.sys.IdentityPluginRouteController;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.sys.SSOSvc;

class IdentityPluginRouteAndAssertionTest {

    private static final String SECRET_CAS = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    private static final String SECRET_LDAP = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

    @Test
    void routeControllerAuthorizesRedirectPrefixScopesCookiesAndBlocksTraversal() {
        IdentityPluginConfig cas = new IdentityPluginConfig(
                "campus-cas", true, "http://cas:8091", SECRET_CAS, 10,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig ldapOnly = new IdentityPluginConfig(
                "corp-ldap", true, "http://ldap:8090", SECRET_LDAP, 20,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());

        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(cas, ldapOnly), "/wenshu");
        IdentityPluginRouteController controller = new IdentityPluginRouteController(registry, null);

        ResponseEntity<Void> ok = controller.route("/wenshu/identity-plugins/campus-cas/callback?ticket=ST-123", "/wenshu");
        assertEquals(204, ok.getStatusCode().value());
        assertEquals("http://cas:8091", ok.getHeaders().getFirst(IdentityPluginRouteController.HEADER_UPSTREAM));
        assertEquals("/v1/redirect/callback?ticket=ST-123", ok.getHeaders().getFirst(IdentityPluginRouteController.HEADER_PROXY_PATH));
        assertEquals("/wenshu/identity-plugins/campus-cas", ok.getHeaders().getFirst(IdentityPluginRouteController.HEADER_PREFIX));
        assertEquals("/wenshu/identity-plugins/campus-cas/", ok.getHeaders().getFirst(IdentityPluginRouteController.HEADER_COOKIE_PATH));

        // Password-only plugin, unknown plugin, and path traversal attempts are all refused with 403 (never 404).
        assertEquals(403, controller.route("/wenshu/identity-plugins/corp-ldap/login", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/unknown/login", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/campus-cas/../../v1/auth/password", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/campus-cas/%2e%2e/manifest", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/campus-cas/a%5cb", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/campus-cas/login%0d%0aX-Injected:1", "/wenshu").getStatusCode().value());
        assertEquals(403, controller.route("/wenshu/identity-plugins/campus-cas/login?a=1\r\n", "/wenshu").getStatusCode().value());
    }

    @Test
    void assertionControllerVerifiesSignatureEnforcesRelativeRedirectAndReturnsCallbacks() {
        IdentityPluginConfig cas = new IdentityPluginConfig(
                "campus-cas", true, "http://cas:8091", SECRET_CAS, 10,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig ldapOnly = new IdentityPluginConfig(
                "corp-ldap", true, "http://ldap:8090", SECRET_LDAP, 20,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());

        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(cas, ldapOnly), "/wenshu");
        IdentityPluginSigner signer = new IdentityPluginSigner(Clock.fixed(Instant.parse("2026-12-01T10:00:00Z"), ZoneOffset.UTC));
        SSOSvc ssoSvc = mock(SSOSvc.class);
        when(ssoSvc.issuePluginLoginTicket(any(), eq("campus-cas"), any()))
                .thenReturn(new SSOSvc.PluginTicketIssueResult("tkt-123", false, 300));

        IdentityPluginAssertionController controller = new IdentityPluginAssertionController(registry, signer, ssoSvc);
        String path = "/internal/identity-plugins/campus-cas/assertions";

        // 1. Valid signed assertion with same-site redirect succeeds.
        byte[] okBody = """
                {
                  "contractVersion": "v1",
                  "requestId": "req-1",
                  "identity": {"loginCode": "alice", "userName": "Alice"},
                  "redirect": "/#/dashboards?tab=1"
                }
                """.getBytes(StandardCharsets.UTF_8);
        Map<String, String> okHeaders = signer.signHeaders("campus-cas", SECRET_CAS, "POST", path, okBody);
        var okResp = controller.assertIdentity(
                "campus-cas",
                okHeaders.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                okHeaders.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                okHeaders.get(IdentityPluginContract.HEADER_TIMESTAMP),
                okHeaders.get(IdentityPluginContract.HEADER_NONCE),
                okHeaders.get(IdentityPluginContract.HEADER_SIGNATURE),
                okBody, null);
        assertEquals(200, okResp.getStatusCode().value());
        assertEquals("ticket_issued", okResp.getBody().get("status"));
        assertEquals("tkt-123", okResp.getBody().get("ticket"));
        assertEquals("/wenshu/#/auth/callback?ticket=tkt-123&redirect=%2F%23%2Fdashboards%3Ftab%3D1",
                okResp.getBody().get("callbackUrl"));

        // 2. External open-redirect attempt is rejected with 400.
        byte[] evilRedirectBody = """
                {
                  "contractVersion": "v1",
                  "requestId": "req-2",
                  "identity": {"loginCode": "alice"},
                  "redirect": "https://evil.example/phish"
                }
                """.getBytes(StandardCharsets.UTF_8);
        Map<String, String> evilHeaders = signer.signHeaders("campus-cas", SECRET_CAS, "POST", path, evilRedirectBody);
        var evilResp = controller.assertIdentity(
                "campus-cas",
                evilHeaders.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                evilHeaders.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                evilHeaders.get(IdentityPluginContract.HEADER_TIMESTAMP),
                evilHeaders.get(IdentityPluginContract.HEADER_NONCE),
                evilHeaders.get(IdentityPluginContract.HEADER_SIGNATURE),
                evilRedirectBody, null);
        assertEquals(400, evilResp.getStatusCode().value());

        // 3. Password-only plugin secret cannot call assertions (403 CAPABILITY_DISABLED).
        var forbiddenCap = controller.assertIdentity("corp-ldap", "v1", "corp-ldap", "0", "nonce-12345678", "v1=x", okBody, null);
        assertEquals(403, forbiddenCap.getStatusCode().value());

        // 4. Business rejection returns 403 + safe errorCallbackUrl.
        when(ssoSvc.issuePluginLoginTicket(any(), eq("campus-cas"), any()))
                .thenThrow(new IdentityPluginException(403, "BUILTIN_ACCOUNT_FORBIDDEN", "Built-in forbidden", false));
        byte[] refuseBody = """
                {"contractVersion":"v1","requestId":"req-3","identity":{"loginCode":"superAdmin"}}
                """.getBytes(StandardCharsets.UTF_8);
        Map<String, String> refuseHeaders = signer.signHeaders("campus-cas", SECRET_CAS, "POST", path, refuseBody);
        var refuseResp = controller.assertIdentity(
                "campus-cas",
                refuseHeaders.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                refuseHeaders.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                refuseHeaders.get(IdentityPluginContract.HEADER_TIMESTAMP),
                refuseHeaders.get(IdentityPluginContract.HEADER_NONCE),
                refuseHeaders.get(IdentityPluginContract.HEADER_SIGNATURE),
                refuseBody, null);
        assertEquals(403, refuseResp.getStatusCode().value());
        assertEquals("/wenshu/#/auth/callback?errorCode=BUILTIN_ACCOUNT_FORBIDDEN",
                refuseResp.getBody().get("errorCallbackUrl"));
    }
}
