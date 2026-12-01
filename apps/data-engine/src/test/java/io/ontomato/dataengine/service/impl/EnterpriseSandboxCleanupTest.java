package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.RAGMain;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.DataSandboxService;
import io.ontomato.dataengine.service.SandboxDeployment;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.IdentityRuntimeSettings;
import io.ontomato.dataengine.service.agent.AgentJson;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.EnterpriseIdentityRuntimeSettings;
import java.util.Base64;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;

/** Enterprise application discovery, persisted configuration reads and real PostgreSQL deletion. */
class EnterpriseSandboxCleanupTest {
    @ParameterizedTest
    @ValueSource(strings = {"off", "enforced"})
    void unchangedPersistedConnectionCleansOldBindingsAndChangedSourcesAreRefused(String mode) {
        String url = Objects.requireNonNull(System.getenv("ONTOMATO_TEST_POSTGRES_URL"),
                "Set ONTOMATO_TEST_POSTGRES_URL to a disposable PostgreSQL database");
        String user = System.getenv("ONTOMATO_TEST_POSTGRES_USER");
        String password = System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD");
        var admin = new JdbcTemplate(new DriverManagerDataSource(url, user, password));
        String schema = "enterprise_cleanup_" + UUID.randomUUID().toString().replace("-", "");
        admin.execute("CREATE SCHEMA " + schema);
        String sourceUrl = url + "?currentSchema=" + schema;
        var jdbc = new JdbcTemplate(new DriverManagerDataSource(sourceUrl, user, password));
        try {
            new WebApplicationContextRunner().withUserConfiguration(RAGMain.class)
                    .withPropertyValues(
                            "spring.autoconfigure.exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration",
                            "ontomato.connection-secrets.mode=" + mode,
                            "ontomato.connection-secrets.key=" + Base64.getEncoder().encodeToString(new byte[32]))
                    .withInitializer(context -> context.addBeanFactoryPostProcessor(factory -> {
                        // Discover the actual edition, without starting unrelated jobs, models or databases.
                        for (String name : factory.getBeanDefinitionNames())
                            factory.getBeanDefinition(name).setLazyInit(true);
                        factory.registerSingleton("jdbcTemplate", jdbc);
                        factory.registerSingleton("userPermissionSvcImpl", mock(UserPermissionSvc.class));
                        factory.registerSingleton("userSvcImpl", mock(UserSvc.class));
                    }))
                    .run(context -> {
                        assertNull(context.getStartupFailure());
                        assertInstanceOf(EnterpriseIdentityRuntimeSettings.class, context.getBean(IdentityRuntimeSettings.class));
                        var configs = context.getBean(BusinessConfigService.class);
                        assertInstanceOf(BusinessConfigServiceImpl.class, configs);
                        var registry = context.getBean(DataAdapterRegistry.class);
                        assertTrue(registry.isInstalled("m3"));
                        var config = new BusinessConfig();
                        config.setDataAdapter("postgresql");
                        var connection = new DataAdapterConnection();
                        connection.put("url", sourceUrl);
                        connection.put("user", user);
                        connection.put("password", password);
                        connection.put("company", null);
                        config.getDataAdapterConnections().put("postgresql", connection);
                        configs.set(config, "cleanup-domain");
                        var first = configs.get("cleanup-domain").getDataAdapterConnections().get("postgresql");
                        var second = configs.get("cleanup-domain").getDataAdapterConnections().get("postgresql");
                        assertNotSame(first, second);
                        assertEquals(first, second);
                        assertTrue(second.containsKey("company"));
                        assertNull(second.get("company"));
                        assertEquals(password, second.get("password"));
                        var stored = JSON.parseObject(jdbc.queryForObject(
                                "SELECT content FROM business_config WHERE id='cleanup-domain'", String.class));
                        assertEquals(mode.equals("enforced"), stored.getJSONObject("dataAdapterConnections")
                                .getJSONObject("postgresql").getString("password").startsWith(SecretCipher.PREFIX));

                        var rule = JSON.parseObject("{\"classDef\":[{\"className\":\"item\",\"attrs\":[{\"name\":\"id\",\"type\":\"varchar\",\"primaryKey\":true}]}],\"relationship_rule\":{}}");
                        var rules = mock(JSONRuleDao.class);
                        when(rules.query("cleanup-domain")).thenReturn(rule);
                        var vectors = new VectorResourceDao();
                        ReflectionTestUtils.setField(vectors, "jdbcTemplate", jdbc);
                        var deployment = mock(SandboxDeployment.class);
                        when(deployment.tag()).thenReturn("dep001");
                        when(deployment.operationLock()).thenReturn(new java.util.concurrent.locks.ReentrantLock());
                        var grants = mock(QueryGrantService.class);
                        var sandbox = new DataSandboxService(jdbc, null, rules, configs, grants, null, deployment);
                        ReflectionTestUtils.setField(sandbox, "dataAdapterRegistry", registry);
                        ReflectionTestUtils.setField(sandbox, "vectorResourceDao", vectors);
                        sandbox.initialize();
                        long expiresAt = System.currentTimeMillis() + 60_000;
                        String id = sandbox.open("cleanup-domain", "owner", "cleanup", expiresAt, List.of("item"));
                        var binding = JSON.parseObject(jdbc.queryForObject(
                                "SELECT (data->'binding')::text FROM data_sandboxes WHERE id=?", String.class, id));
                        String legacyHash = AgentJson.hash(JSON.parseObject(JSON.toJSONString(first)));
                        assertEquals(legacyHash, binding.getJSONObject("connectionHashes").getString("postgresql"));
                        assertNotEquals(legacyHash, AgentJson.hash(second));
                        assertEquals(1, tableCount(jdbc, schema));
                        for (String field : List.of("url", "user", "password", "company")) {
                            var changed = configs.get("cleanup-domain");
                            changed.getDataAdapterConnections().get("postgresql").put(field, "replacement");
                            configs.set(changed, "cleanup-domain");
                            var failure = assertThrows(org.springframework.web.server.ResponseStatusException.class,
                                    () -> sandbox.resolveTarget(id, "cleanup-domain"));
                            assertEquals("SANDBOX_CHANGED", failure.getReason());
                            assertEquals(1, tableCount(jdbc, schema));
                            configs.set(config, "cleanup-domain");
                        }
                        sandbox.close(id, "cleanup-domain");
                        assertEquals(0, tableCount(jdbc, schema));
                    });
        } finally {
            admin.execute("DROP SCHEMA " + schema + " CASCADE");
        }
    }

    private int tableCount(JdbcTemplate jdbc, String schema) {
        return jdbc.queryForObject("SELECT count(*) FROM information_schema.tables WHERE table_schema=? AND starts_with(table_name, 'ot_sb_dep001_')",
                Integer.class, schema);
    }
}
