package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import java.io.IOException;
import java.lang.reflect.Proxy;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;

import cn.hutool.core.util.CharsetUtil;
import cn.hutool.crypto.asymmetric.KeyType;
import cn.hutool.crypto.asymmetric.RSA;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import com.alibaba.fastjson2.JSONObject;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.ProductionEnvironmentLoginPolicy;
import io.ontomato.dataengine.service.SchemaPermissionService;
import io.ontomato.dataengine.service.VectorResourceService;

class EnterpriseProductionEnvironmentLoginAssemblyTest {

    @Test
    void configuredAccountLogsInAndMissingAccountDoesNotReadAnonymously() throws Exception {
        DataRagConfig config = new DataRagConfig();
        try (Remote remote = new Remote(config);
                AnnotationConfigApplicationContext ctx = remote.open()) {
            assertEquals(1, ctx.getBeansOfType(ProductionEnvironmentLoginPolicy.class).size());
            EnvServiceImpl service = ctx.getBean(EnvServiceImpl.class);
            config.setProductionEnvUser("acct");
            config.setProductionEnvPwd("pw");
            four(service, remote);

            config.setProductionEnvUser(null);
            config.setProductionEnvPwd(null);
            failsBeforeRemoteRead(service, remote);

            config.setProductionEnvUser("");
            config.setProductionEnvPwd("");
            four(service, remote);

            config.setProductionEnvUser("   ");
            config.setProductionEnvPwd("pw");
            four(service, remote);
            verifyNoInteractions(remote.vectorResourceDao, remote.actionDao, remote.metricViewService, remote.functionDao);
        }
    }

    private static void four(EnvServiceImpl service, Remote remote) throws Exception {
        remote.hits.clear();
        Exception schema = assertThrows(Exception.class, () -> service.importSchema(new FixedUser()));
        assertEquals("Failed to get class and relationship definitions of the production environment", schema.getMessage());
        assertLoggedIn(remote, "GET", "/admin/getSchema");

        remote.hits.clear();
        JSONObject dsl = new JSONObject();
        dsl.put("query", "orders");
        assertEquals(0, service.executeDslInProductionEnv(dsl).getJSONArray("rows").size());
        assertLoggedIn(remote, "POST", "/dsl/executeV1");

        remote.hits.clear();
        assertEquals("red", service.queryDistinctAttrValueInProductionEnv("Order", "color", null, 0));
        assertLoggedIn(remote, "POST", "/admin/queryDistinctAttrValue");

        remote.hits.clear();
        assertEquals("{\"items\":1}", service.queryBusinessKnowledgeInProductionEnv("q", null));
        assertLoggedIn(remote, "POST", "/knowledge/findknowledge");
    }

    private static void failsBeforeRemoteRead(EnvServiceImpl service, Remote remote) {
        remote.hits.clear();
        assertClosed(() -> service.importSchema(new FixedUser()), remote);
        assertClosed(() -> service.executeDslInProductionEnv(new JSONObject()), remote);
        assertClosed(() -> service.queryDistinctAttrValueInProductionEnv("Order", "color", null, 0), remote);
        assertClosed(() -> service.queryBusinessKnowledgeInProductionEnv("q", 1), remote);
    }

    private static void assertClosed(Call call, Remote remote) {
        remote.hits.clear();
        Exception ex = assertThrows(Exception.class, call::run);
        assertEquals("Login to the production environment failed", ex.getMessage());
        assertTrue(remote.hits.isEmpty());
    }

    private static void assertLoggedIn(Remote remote, String method, String dataPath) {
        assertEquals("/sso/publicKey", remote.hits.get(0).path());
        assertEquals("GET", remote.hits.get(0).method());
        assertEquals("/sso/doLogin", remote.hits.get(1).path());
        assertEquals("POST", remote.hits.get(1).method());
        assertTrue(remote.hits.get(1).body().contains("\"loginCode\""));
        assertTrue(remote.hits.get(1).body().contains("\"password\""));
        assertEquals(3, remote.hits.size());
        assertEquals(dataPath, remote.hits.get(2).path());
        assertEquals(method, remote.hits.get(2).method());
        assertEquals("issued-tk", remote.hits.get(2).tk());
    }

    private interface Call {
        void run() throws Exception;
    }

    private static final class FixedUser implements User {
        public String getId() { return "u"; }
        public String getLoginCode() { return "u"; }
        public String getUserName() { return "u"; }
        public boolean isEnable() { return true; }
        public String getDomainId() { return "d1"; }
    }

    static final class Remote implements AutoCloseable {
        final List<Hit> hits = new ArrayList<>();
        final VectorResourceDao vectorResourceDao = mock(VectorResourceDao.class);
        final ActionDao actionDao = mock(ActionDao.class);
        final MetricViewService metricViewService = mock(MetricViewService.class);
        final FunctionDao functionDao = mock(FunctionDao.class);
        private final String currentPublicKey;
        private final HttpServer server;
        private final DataRagConfig config;

        Remote(DataRagConfig config) throws Exception {
            this.config = config;
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048);
            KeyPair pair = generator.generateKeyPair();
            this.currentPublicKey = Base64.getEncoder().encodeToString(pair.getPublic().getEncoded());
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/", exchange -> {
                String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                hits.add(new Hit(
                        exchange.getRequestMethod(),
                        exchange.getRequestURI().getPath(),
                        exchange.getRequestHeaders().getFirst("tk"),
                        body));
                byte[] response = payload(exchange.getRequestURI().getPath()).getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().add("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, response.length);
                exchange.getResponseBody().write(response);
                exchange.close();
            });
            server.start();
            config.setProductionEnvUrl("http://127.0.0.1:" + server.getAddress().getPort());
        }

        AnnotationConfigApplicationContext open() {
            AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext();
            context.addBeanFactoryPostProcessor(factory -> {
                factory.registerResolvableDependency(DataRagConfig.class, config);
                factory.registerResolvableDependency(BusinessConfigService.class, unused(BusinessConfigService.class));
                factory.registerResolvableDependency(io.ontomato.dataengine.dataAdapter.DataAdapterRegistry.class, new io.ontomato.dataengine.dataAdapter.DataAdapterRegistry(List.of(), config));
                factory.registerResolvableDependency(AdminService.class, unused(AdminService.class));
                factory.registerResolvableDependency(SchemaPermissionService.class, unused(SchemaPermissionService.class));
                factory.registerResolvableDependency(VectorResourceDao.class, vectorResourceDao);
                factory.registerResolvableDependency(VectorResourceService.class, unused(VectorResourceService.class));
                factory.registerResolvableDependency(ActionDao.class, actionDao);
                factory.registerResolvableDependency(MetricViewService.class, metricViewService);
                factory.registerResolvableDependency(FunctionDao.class, functionDao);
            });
            context.register(EnterpriseProductionEnvironmentLoginAssembly.class, EnvServiceImpl.class);
            context.refresh();
            return context;
        }

        private String payload(String path) {
            if ("/sso/publicKey".equals(path)) {
                return "{\"success\":true,\"code\":200,\"data\":{\"publicKey\":\"" + currentPublicKey + "\",\"algorithm\":\"RSA/ECB/PKCS1Padding\"}}";
            }
            if ("/sso/doLogin".equals(path)) {
                return "{\"success\":true,\"data\":{\"tk\":\"issued-tk\"}}";
            }
            if ("/admin/getSchema".equals(path)) {
                return "{\"success\":false}";
            }
            if ("/admin/queryDistinctAttrValue".equals(path)) {
                return "{\"success\":true,\"data\":\"red\"}";
            }
            if ("/knowledge/findknowledge".equals(path)) {
                return "{\"items\":1}";
            }
            return "{\"rows\":[]}";
        }

        public void close() {
            server.stop(0);
        }
    }

    record Hit(String method, String path, String tk, String body) {
    }

    private static Object unused(Class<?> type) {
        return Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] { type }, (proxy, method, args) -> {
            if (method.getDeclaringClass() == Object.class) {
                if ("toString".equals(method.getName())) {
                    return type.getSimpleName();
                }
                if ("hashCode".equals(method.getName())) {
                    return 0;
                }
                return false;
            }
            throw new IllegalStateException(method.getName());
        });
    }
}
