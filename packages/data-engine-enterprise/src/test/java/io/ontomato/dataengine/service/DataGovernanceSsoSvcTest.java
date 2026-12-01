package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.context.properties.source.MapConfigurationPropertySource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.support.PropertiesLoaderUtils;
import org.springframework.util.PropertyPlaceholderHelper;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import io.ontomato.dataengine.config.DataGovernanceProps;
import io.ontomato.dataengine.config.SSOProps;

/**
 * The data-governance SSO ticket against a local synthetic platform: the signed request the external platform
 * receives, the jump address returned to the "data governance" tab, and the failures that must not turn into a
 * jump. These are the workbench cases that owned this request before the move to the data engine.
 */
class DataGovernanceSsoSvcTest {

    static final String SSO_TICKET_PATH = "/api/v1/sso/tickets";

    static final String SECRET = "test-sso-secret";

    static final String SUCCESS = "{\"code\":200,\"message\":\"success\",\"data\":{\"ticket\":\"sso_tkt_test\","
            + "\"expires_in\":60,\"redirect_url\":\"https://governance.test/sso/callback?ticket=sso_tkt_test\"}}";

    record Captured(String method, String path, Headers headers, String body) {

        String header(String name) {
            List<String> values = headers.get(name);
            return values == null || values.isEmpty() ? null : values.get(0);
        }
    }

    final List<Captured> calls = new ArrayList<>();

    HttpServer server;

    DataGovernanceProps props;

    volatile int responseStatus;

    volatile String responseBody;

    @BeforeEach
    void start() throws IOException {
        responseStatus = 200;
        responseBody = SUCCESS;
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext(SSO_TICKET_PATH, exchange -> {
            calls.add(new Captured(exchange.getRequestMethod(), exchange.getRequestURI().getPath(),
                    exchange.getRequestHeaders(),
                    new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8)));
            respond(exchange, responseStatus, responseBody);
        });
        server.start();
        props = new DataGovernanceProps();
        props.setUrl("http://127.0.0.1:" + server.getAddress().getPort());
        props.getSso().setClientSecret(SECRET);
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    static void respond(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    DataGovernanceSsoSvc service() {
        return new DataGovernanceSsoSvc(props);
    }

    static DataGovernanceSsoSvc.Requester requester(String userId, String loginCode, String userName,
            String domainName) {
        return new DataGovernanceSsoSvc.Requester(userId, loginCode, userName, domainName);
    }

    Captured onlyCall() {
        assertEquals(1, calls.size());
        return calls.get(0);
    }

    static String signature(String signText) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        return HexFormat.of().formatHex(mac.doFinal(signText.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void requestsAnOntologyModelingTicketWithTheLoginDomainName() throws Exception {
        String redirectUrl = service().createSsoUrl(
                requester("10001", "zhangsan-login", "张三", "  研发 A 组  "), "/overview", "ontology_modeling");

        // The modelling entry keeps the platform's own address instead of taking the configured host.
        assertEquals("https://governance.test/sso/callback?ticket=sso_tkt_test", redirectUrl);
        Captured call = onlyCall();
        assertEquals("POST", call.method());
        assertEquals(SSO_TICKET_PATH, call.path());
        assertEquals("wenshu", call.header("X-SSO-Client-Id"));
        String timestamp = call.header("X-SSO-Timestamp");
        String nonce = call.header("X-SSO-Nonce");
        assertTrue(Math.abs(Long.parseLong(timestamp) - System.currentTimeMillis() / 1000) <= 5);
        assertDoesNotThrow(() -> UUID.fromString(nonce));
        assertEquals("{\"provider\":\"wenshu\",\"external_user_id\":\"10001\",\"username\":\"zhangsan-login\","
                + "\"display_name\":\"张三\",\"email\":\"\",\"mobile\":\"\",\"entry_type\":\"ontology_modeling\","
                + "\"namespace\":\"研发 A 组\"}", call.body());
        assertEquals(signature(
                "POST\n" + SSO_TICKET_PATH + "\n" + timestamp + "\n" + nonce + "\n" + call.body()),
                call.header("X-SSO-Signature"));
    }

    @Test
    void rejectsAnOntologyModelingJumpWhenTheLoginDomainNameIsBlank() {
        DataGovernanceSsoSvc.SsoException e = assertThrows(DataGovernanceSsoSvc.SsoException.class,
                () -> service().createSsoUrl(requester("10001", "zhangsan-login", "张三", "   "), "/overview",
                        "ontology_modeling"));
        assertEquals(400, e.status());
        assertTrue(calls.isEmpty());
    }

    @Test
    void forwardsTheTargetPathWithoutNamespaceAndRewritesTheHost() {
        String redirectUrl = service().createSsoUrl(requester("10001", "zhangsan-login", "张三", null),
                "/dags?theme=dark", "");

        assertEquals(props.getUrl() + "/sso/callback?ticket=sso_tkt_test", redirectUrl);
        Captured call = onlyCall();
        assertEquals("{\"provider\":\"wenshu\",\"external_user_id\":\"10001\",\"username\":\"zhangsan-login\","
                + "\"display_name\":\"张三\",\"email\":\"\",\"mobile\":\"\",\"target_path\":\"/dags?theme=dark\"}",
                call.body());
    }

    @Test
    void fallsBackToTheLoginCodeOrUserIdForTheExternalName() {
        assertEquals("{\"provider\":\"wenshu\",\"external_user_id\":\"u1\",\"username\":\"u1\","
                + "\"display_name\":\"u1\",\"email\":\"\",\"mobile\":\"\",\"target_path\":\"/overview\"}",
                bodyFor(requester("u1", null, null, null)));

        calls.clear();
        assertEquals("{\"provider\":\"wenshu\",\"external_user_id\":\"u1\",\"username\":\"login-a\","
                + "\"display_name\":\"login-a\",\"email\":\"\",\"mobile\":\"\",\"target_path\":\"/overview\"}",
                bodyFor(requester("u1", "login-a", "   ", null)));
    }

    private String bodyFor(DataGovernanceSsoSvc.Requester identity) {
        service().createSsoUrl(identity, "/overview", "");
        return onlyCall().body();
    }

    @Test
    void rejectsGovernanceJumpsLocallyWhenConfigurationIsMissing() {
        props.getSso().setClientSecret("   ");
        assertNotConfigured();

        props.getSso().setClientSecret(SECRET);
        props.setUrl("");
        assertNotConfigured();

        assertTrue(calls.isEmpty());
    }

    private void assertNotConfigured() {
        DataGovernanceSsoSvc.SsoException e = assertThrows(DataGovernanceSsoSvc.SsoException.class,
                () -> service().createSsoUrl(requester("10001", "zhangsan-login", "张三", null), "/overview", ""));
        assertEquals(503, e.status());
        assertEquals("DATA_GOVERNANCE_SSO_NOT_CONFIGURED", e.code());
    }

    @Test
    void upstreamFailuresKeepTheUpstreamStatusAndMessage() {
        responseStatus = 401;
        responseBody = "{\"message\":\"ticket rejected\"}";
        DataGovernanceSsoSvc.SsoException e = assertThrows(DataGovernanceSsoSvc.SsoException.class,
                () -> service().createSsoUrl(requester("10001", "zhangsan-login", "张三", null), "/overview", ""));
        assertEquals(401, e.status());
        assertEquals("ticket rejected", e.getMessage());

        // A failure body that is not JSON still reports the status instead of looking like success.
        responseBody = "not json";
        e = assertThrows(DataGovernanceSsoSvc.SsoException.class,
                () -> service().createSsoUrl(requester("10001", "zhangsan-login", "张三", null), "/overview", ""));
        assertEquals(401, e.status());
    }

    @Test
    void aTicketResponseWithoutARedirectUrlFails() {
        responseBody = "{\"code\":200,\"message\":\"success\",\"data\":{\"ticket\":\"sso_tkt_test\",\"expires_in\":60}}";
        DataGovernanceSsoSvc.SsoException e = assertThrows(DataGovernanceSsoSvc.SsoException.class,
                () -> service().createSsoUrl(requester("10001", "zhangsan-login", "张三", null), "/overview", ""));
        assertEquals(502, e.status());
        assertEquals("数据治理平台未返回跳转地址", e.getMessage());
    }

    @Test
    void sourcePropertiesBindThroughActualResources() throws Exception {
        Properties raw = PropertiesLoaderUtils.loadProperties(new ClassPathResource("datarag-enterprise.properties"));
        PropertyPlaceholderHelper placeholders = new PropertyPlaceholderHelper("${", "}", ":", true);

        Properties emptyEnv = new Properties();
        DataGovernanceProps defaults = bind(raw, placeholders, emptyEnv);
        assertEquals("", defaults.getUrl());
        assertEquals("", defaults.getSso().getClientSecret());
        assertFalse(defaults.getSso().getClientId().isBlank());
        assertFalse(defaults.getSso().getProvider().isBlank());

        Properties env = new Properties();
        env.setProperty("DATA_GOVERNANCE_URL", "https://governance.test");
        env.setProperty("SSO_CLIENT_ID", "custom-client");
        env.setProperty("SSO_CLIENT_SECRET", "test-sso-secret");
        env.setProperty("SSO_PROVIDER", "custom-provider");
        DataGovernanceProps configured = bind(raw, placeholders, env);
        assertEquals("https://governance.test", configured.getUrl());
        assertEquals("custom-client", configured.getSso().getClientId());
        assertEquals("test-sso-secret", configured.getSso().getClientSecret());
        assertEquals("custom-provider", configured.getSso().getProvider());

        // The jump address stays under the signed-in identity boundary.
        org.junit.jupiter.api.Assertions.assertTrue(io.ontomato.dataengine.controller.DataGovernanceController.class
                .isAnnotationPresent(io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned.class));
    }

    private static DataGovernanceProps bind(Properties raw, PropertyPlaceholderHelper placeholders, Properties env) {
        Map<String, String> resolved = new HashMap<>();
        raw.stringPropertyNames().stream().filter(key -> key.startsWith("ontomato.data-governance."))
                .forEach(key -> resolved.put(key, placeholders.replacePlaceholders(raw.getProperty(key), env)));
        return new Binder(new MapConfigurationPropertySource(resolved))
                .bind("ontomato.data-governance", DataGovernanceProps.class).get();
    }
}
