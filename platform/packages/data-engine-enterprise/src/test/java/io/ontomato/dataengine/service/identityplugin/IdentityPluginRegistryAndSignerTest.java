package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

import javax.net.ssl.SSLSession;

import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginManifestCache.HealthStatus;

class IdentityPluginRegistryAndSignerTest {

    private static final String SECRET_A = "0123456789abcdef0123456789abcdef";
    private static final String SECRET_B = "fedcba9876543210fedcba9876543210";

    @Test
    void registryParsesYamlResolvesEnvRedactsSecretAndEnforcesSinglePasswordPlugin() {
        String yaml = """
                plugins:
                  - id: corp-ldap
                    enabled: true
                    baseUrl: "http://ldap-plugin:8090/"
                    sharedSecret: "${LDAP_SECRET}"
                    order: 10
                    allowedCapabilities: ["password", "directory"]
                    authPolicy:
                      autoProvision: true
                      provisionDomainIds: ["d1"]
                      provisionRoleNames: ["普通用户"]
                    directoryPolicy:
                      cron: "0 0 2 * * *"
                      targetDomainIds: ["d1"]
                      allowGlobalAccountDelete: true
                  - id: campus-cas
                    enabled: true
                    baseUrl: "http://cas-plugin:8091"
                    sharedSecret: "${CAS_SECRET}"
                    order: 20
                    allowedCapabilities: ["redirect"]
                    authPolicy:
                      allowedDomains: ["d1", "d2"]
                """;
        MockEnvironment env = new MockEnvironment()
                .withProperty("LDAP_SECRET", SECRET_A)
                .withProperty("CAS_SECRET", SECRET_B);

        List<IdentityPluginConfig> parsed = IdentityPluginRegistry.parseDocument(yaml, env);
        IdentityPluginRegistry registry = new IdentityPluginRegistry(parsed, "/wenshu/");

        assertEquals("/wenshu", registry.publicBasePath());
        assertEquals(2, registry.enabled().size());
        assertEquals("corp-ldap", registry.passwordPlugin().orElseThrow().id());
        IdentityPluginConfig ldap = registry.find("corp-ldap").orElseThrow();
        assertEquals("http://ldap-plugin:8090", ldap.baseUrl());
        assertFalse(ldap.toString().contains(SECRET_A), "sharedSecret must never appear in toString");
        assertTrue(ldap.authPolicy().autoProvision());
        assertEquals(Set.of("d1"), ldap.directoryPolicy().targetDomainIds());

        // Second enabled password plugin must fail fast in v1.
        IdentityPluginConfig secondPwd = new IdentityPluginConfig(
                "other-ldap", true, "http://other:8092", SECRET_B, 30,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IllegalStateException dupPwd = assertThrows(IllegalStateException.class,
                () -> new IdentityPluginRegistry(List.of(ldap, secondPwd), ""));
        assertTrue(dupPwd.getMessage().contains("At most one enabled password identity plugin"));

        // Short secret fails fast.
        assertThrows(IllegalStateException.class, () -> new IdentityPluginConfig(
                "bad-secret", true, "http://x:8080", "too-short", 0,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults()));

        // Missing env placeholder fails fast.
        assertThrows(IllegalStateException.class,
                () -> IdentityPluginRegistry.parseDocument(yaml, new MockEnvironment()));
    }

    @Test
    void signerVerifiesValidRequestAndRejectsTamperSkewAndReplayWithoutPollutingNonceCache() {
        Instant base = Instant.parse("2026-12-01T10:00:00Z");
        Clock fixed = Clock.fixed(base, ZoneOffset.UTC);
        IdentityPluginSigner signer = new IdentityPluginSigner(fixed);

        byte[] body = "{\"contractVersion\":\"v1\",\"identity\":{\"loginCode\":\"alice\"}}".getBytes(StandardCharsets.UTF_8);
        String path = "/internal/identity-plugins/campus-cas/assertions";
        Map<String, String> headers = signer.signHeaders("campus-cas", SECRET_A, "POST", path, body);

        // Bad signature with same nonce MUST fail before recording nonce.
        IdentityPluginException badSig = assertThrows(IdentityPluginException.class, () -> signer.verifyIncoming(
                "campus-cas", SECRET_A, "POST", path, body,
                headers.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                headers.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                headers.get(IdentityPluginContract.HEADER_TIMESTAMP),
                headers.get(IdentityPluginContract.HEADER_NONCE),
                "v1=0000000000000000000000000000000000000000000000000000000000000000"));
        assertEquals(401, badSig.httpStatus());
        assertEquals("AUTH_SIGNATURE_INVALID", badSig.errorCode());

        // Real valid request succeeds even with that same nonce (proves bad sig didn't pollute cache).
        assertDoesNotThrow(() -> signer.verifyIncoming(
                "campus-cas", SECRET_A, "POST", path, body,
                headers.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                headers.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                headers.get(IdentityPluginContract.HEADER_TIMESTAMP),
                headers.get(IdentityPluginContract.HEADER_NONCE),
                headers.get(IdentityPluginContract.HEADER_SIGNATURE)));

        // Replaying the exact valid request fails with AUTH_NONCE_REPLAYED.
        IdentityPluginException replay = assertThrows(IdentityPluginException.class, () -> signer.verifyIncoming(
                "campus-cas", SECRET_A, "POST", path, body,
                headers.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                headers.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                headers.get(IdentityPluginContract.HEADER_TIMESTAMP),
                headers.get(IdentityPluginContract.HEADER_NONCE),
                headers.get(IdentityPluginContract.HEADER_SIGNATURE)));
        assertEquals(401, replay.httpStatus());
        assertEquals("AUTH_NONCE_REPLAYED", replay.errorCode());

        // Timestamp outside 300s skew fails with AUTH_TIMESTAMP_SKEW.
        IdentityPluginSigner laterSigner = new IdentityPluginSigner(Clock.fixed(base.plusSeconds(301), ZoneOffset.UTC));
        IdentityPluginException skew = assertThrows(IdentityPluginException.class, () -> laterSigner.verifyIncoming(
                "campus-cas", SECRET_A, "POST", path, body,
                headers.get(IdentityPluginContract.HEADER_CONTRACT_VERSION),
                headers.get(IdentityPluginContract.HEADER_PLUGIN_ID),
                headers.get(IdentityPluginContract.HEADER_TIMESTAMP),
                headers.get(IdentityPluginContract.HEADER_NONCE),
                headers.get(IdentityPluginContract.HEADER_SIGNATURE)));
        assertEquals(401, skew.httpStatus());
        assertEquals("AUTH_TIMESTAMP_SKEW", skew.errorCode());
    }

    @Test
    void manifestCacheIntersectsCapabilitiesValidatesIconsAndDegradesGracefully() {
        IdentityPluginConfig cas = new IdentityPluginConfig(
                "campus-cas", true, "http://cas:8091", SECRET_A, 10,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig badIcon = new IdentityPluginConfig(
                "svg-xss", true, "http://bad:8092", SECRET_B, 20,
                Set.of(Capability.REDIRECT), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());
        IdentityPluginConfig down = new IdentityPluginConfig(
                "down-ldap", true, "http://down:8093", SECRET_B, 30,
                Set.of(Capability.PASSWORD), Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults());

        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(cas, badIcon, down), "/sub");
        IdentityPluginSigner signer = new IdentityPluginSigner();
        AtomicInteger calls = new AtomicInteger();

        IdentityPluginHttpClient stubClient = new IdentityPluginHttpClient(signer) {
            @Override
            protected HttpResponse<String> send(HttpRequest request, Duration timeout, String pluginId, String path) {
                calls.incrementAndGet();
                if ("campus-cas".equals(pluginId)) {
                    // Manifest declares both redirect and directory, but allowedCapabilities only allows redirect.
                    return fakeResponse(200, """
                            {
                              "contractVersion": "v1",
                              "pluginVersion": "1.2.0",
                              "id": "campus-cas",
                              "displayName": {"zh-CN": "校园 CAS", "en": "Campus CAS"},
                              "icon": {"type": "builtin", "name": "shield"},
                              "capabilities": ["redirect", "directory"],
                              "redirect": {
                                "entryPath": "/login",
                                "buttonLabel": {"zh-CN": "使用校园 CAS 登录"},
                                "supportsRedirectParam": true
                              }
                            }
                            """);
                }
                if ("svg-xss".equals(pluginId)) {
                    return fakeResponse(200, """
                            {
                              "contractVersion": "v1",
                              "pluginVersion": "1.0.0",
                              "id": "svg-xss",
                              "displayName": {"zh-CN": "Bad"},
                              "icon": {"type": "dataUrl", "dataUrl": "data:image/svg+xml;base64,PHN2Zz4="},
                              "capabilities": ["redirect"],
                              "redirect": {"entryPath": "/login", "buttonLabel": {"zh-CN": "Bad"}}
                            }
                            """);
                }
                throw new IdentityPluginException(502, "UPSTREAM_UNAVAILABLE", "connection refused", true);
            }
        };

        IdentityPluginManifestCache cache = new IdentityPluginManifestCache(
                registry, stubClient, Clock.systemUTC(), Duration.ofSeconds(60));

        var providers = cache.publicProviders();
        assertFalse(providers.hasPasswordPlugin());
        assertEquals(1, providers.redirectProviders().size());
        var pub = providers.redirectProviders().getFirst();
        assertEquals("campus-cas", pub.id());
        assertEquals("/sub/identity-plugins/campus-cas/login", pub.entryUrl());

        var casState = cache.getState("campus-cas").orElseThrow();
        assertEquals(HealthStatus.READY, casState.status());
        assertEquals(Set.of(Capability.REDIRECT), casState.effectiveCapabilities());

        assertEquals(HealthStatus.INCOMPATIBLE, cache.getState("svg-xss").orElseThrow().status());
        assertEquals(HealthStatus.UNAVAILABLE, cache.getState("down-ldap").orElseThrow().status());

        // Cached within TTL: second call does not hit HTTP again.
        int before = calls.get();
        cache.publicProviders();
        assertEquals(before, calls.get());
    }

    static HttpResponse<String> fakeResponse(int status, String body) {
        return new HttpResponse<>() {
            @Override public int statusCode() { return status; }
            @Override public HttpRequest request() { return null; }
            @Override public Optional<HttpResponse<String>> previousResponse() { return Optional.empty(); }
            @Override public HttpHeaders headers() { return HttpHeaders.of(Map.of(), (a, b) -> true); }
            @Override public String body() { return body; }
            @Override public Optional<SSLSession> sslSession() { return Optional.empty(); }
            @Override public URI uri() { return URI.create("http://plugin.test"); }
            @Override public HttpClient.Version version() { return HttpClient.Version.HTTP_1_1; }
        };
    }
}
