package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.BusinessConfigDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DslAdapterExecution;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceAdapterProvider;
import io.ontomato.dataengine.dataAdapter.PostgreAdapterProvider;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeCreate;
import io.ontomato.dataengine.service.impl.AdminServiceImpl;
import io.ontomato.dataengine.service.impl.BusinessConfigServiceImpl;
import io.ontomato.dataengine.service.impl.OntologyModelServiceImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * End-to-end PostgreSQL verification of the new-domain creation order (PR #154):
 * initializing an empty domain's config and ontology rule, immediately installing Episteme,
 * and then creating a business class must land that business class in the business schema
 * and never in Episteme's managed schema.
 */
class EpistemeDomainCreationRoutingPostgresTest {

    @Test
    @SuppressWarnings("unchecked")
    void immediateEpistemeInstallOnNewEmptyDomainKeepsNewBusinessClassInBusinessSchema() throws Exception {
        try (var db = new PostgresTestDatabase()) {
            JdbcTemplate jdbc = db.open();
            String domain = "episteme-new-domain-" + UUID.randomUUID();
            String businessSchema = "biz_" + UUID.randomUUID().toString().replace("-", "");
            String epistemeSchema = EpistemeSchema.schema(domain);

            String baseUrl = System.getenv("ONTOMATO_TEST_POSTGRES_URL");
            String user = System.getenv("ONTOMATO_TEST_POSTGRES_USER");
            String password = System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD");

            var platformDb = new JdbcProps();
            platformDb.setUrl(baseUrl);
            platformDb.setUsername(user);
            platformDb.setPassword(password);

            var dataRagConfig = new DataRagConfig();
            dataRagConfig.setDataAdapter("postgresql");

            var businessConfigDao = new BusinessConfigDao();
            ReflectionTestUtils.setField(businessConfigDao, "jdbcTemplate", jdbc);
            businessConfigDao.initIndex();
            var jsonRuleDao = new JSONRuleDao();
            ReflectionTestUtils.setField(jsonRuleDao, "jdbcTemplate", jdbc);
            jsonRuleDao.initIndex();

            var businessConfigService = new BusinessConfigServiceImpl();
            ReflectionTestUtils.setField(businessConfigService, "dataRagConfig", dataRagConfig);
            ReflectionTestUtils.setField(businessConfigService, "businessConfigDao", businessConfigDao);

            var multiProvider = new MultiDataSourceAdapterProvider();
            var registry = new DataAdapterRegistry(
                    List.of(new PostgreAdapterProvider(), multiProvider), dataRagConfig, platformDb);
            ReflectionTestUtils.setField(multiProvider, "registry", registry);

            var langService = mock(LangService.class);
            when(langService.get(any(), anyString())).thenAnswer(call -> call.getArgument(1));

            var adminService = new AdminServiceImpl();
            ReflectionTestUtils.setField(adminService, "jsonRuleDao", jsonRuleDao);
            ReflectionTestUtils.setField(adminService, "businessConfigService", businessConfigService);
            ReflectionTestUtils.setField(adminService, "dataAdapterRegistry", registry);
            ReflectionTestUtils.setField(adminService, "langService", langService);
            ReflectionTestUtils.setField(adminService, "auditLogDao", mock(AuditLogDao.class));

            var modelService = new OntologyModelServiceImpl();
            ReflectionTestUtils.setField(modelService, "adminService", adminService);
            ReflectionTestUtils.setField(modelService, "dataAdapterRegistry", registry);
            ReflectionTestUtils.setField(modelService, "businessConfigService", businessConfigService);
            ReflectionTestUtils.setField(modelService, "langService", langService);
            ReflectionTestUtils.setField(modelService, "auditLogDao", mock(AuditLogDao.class));

            var episteme = new EpistemeSchema(jdbc, adminService, businessConfigService);
            var adminUser = mock(User.class);
            when(adminUser.getDomainId()).thenReturn(domain);
            when(adminUser.getId()).thenReturn("admin-1");
            when(adminUser.getUserName()).thenReturn("Admin");

            jdbc.execute("CREATE SCHEMA \"" + businessSchema + "\"");
            try {
                // 1. New empty domain creation sequence: initializeBusinessConfig -> empty ontology -> Episteme install.
                businessConfigService.initializeBusinessConfig(domain);
                adminService.setPrettyJSONRule(JSONObject.of(
                        "datasetDesc", "",
                        "classDefs", new JSONArray(),
                        "classList", new JSONArray(),
                        "relationshipDefs", new JSONObject()), domain);
                episteme.install(domain);

                BusinessConfig afterInstall = businessConfigService.get(domain);
                assertEquals("postgresql", afterInstall.getDataAdapter());
                assertNull(afterInstall.getMultiDataSource());
                assertNotNull(afterInstall.getEpisteme());
                assertEquals(epistemeSchema, afterInstall.getEpisteme().getSchema());

                // 2. Create a new business object type without selecting any data source.
                var created = modelService.createObjectType(
                        new ObjectTypeCreate("customer", "id", "Customer", "Business customer"), adminUser, "en");
                assertEquals("customer", created.className());

                Map<String, Object> rule = adminService.getJSONRule(domain);
                Map<String, Object> customerDef = ((List<Map<String, Object>>) rule.get("classDef")).stream()
                        .filter(def -> "customer".equals(def.get("className")))
                        .findFirst().orElseThrow();

                // 3. Before any business DB connection is configured, writing customer fails cleanly
                //    and MUST NOT create a customer table inside Episteme's schema.
                DataAdapter unconfiguredBizAdapter = registry.create(afterInstall, rule);
                assertThrows(RuntimeException.class, () -> unconfiguredBizAdapter.createClass("", customerDef));
                assertEquals(0, tableCount(jdbc, epistemeSchema, "customer"));

                // 4. Configure the domain's business PostgreSQL schema via BusinessConfigService.set (preserving episteme).
                var bizConn = new DataAdapterConnection();
                bizConn.put("url", baseUrl + (baseUrl.contains("?") ? "&" : "?") + "currentSchema=" + businessSchema);
                bizConn.put("user", user);
                bizConn.put("password", password);
                afterInstall.getDataAdapterConnections().put("postgresql", bizConn);
                businessConfigService.set(afterInstall, domain);

                BusinessConfig afterBizSave = businessConfigService.get(domain);
                assertEquals("postgresql", afterBizSave.getDataAdapter());
                assertNull(afterBizSave.getMultiDataSource());
                assertEquals(epistemeSchema, afterBizSave.getEpisteme().getSchema());

                // 5. Provision & write customer through the domain adapter: lands ONLY in businessSchema, never epistemeSchema.
                DataAdapter runtimeAdapter = registry.create(afterBizSave, rule);
                runtimeAdapter.createClass("", customerDef);
                runtimeAdapter.insertObjects("", customerDef, JSONArray.of(JSONObject.of("id", "cust-1")));

                assertEquals(1, tableCount(jdbc, businessSchema, "customer"));
                assertEquals(0, tableCount(jdbc, epistemeSchema, "customer"));
                assertEquals(0, tableCount(jdbc, businessSchema, "episteme_space"));
                assertEquals(1, tableCount(jdbc, epistemeSchema, "episteme_space"));

                // 6. Runtime DSL reads hit businessSchema for customer and epistemeSchema for episteme_space.
                jdbc.update("INSERT INTO " + EpistemeSchema.table(domain, "episteme_space")
                        + " (id, title, owner_id, labels, state) VALUES ('sp-1', 'General', 'admin-1', '[]', 'active')");

                String customerQuery = dsl("customer", "id");
                String customerRes = DslAdapterExecution.execute(
                        runtimeAdapter, customerQuery, "s1", DslExecutionMode.RAW, new ArrayList<>());
                assertTrue(customerRes.contains("cust-1"), customerRes);
                assertFalse(customerRes.contains("sp-1"), customerRes);

                String spaceQuery = dsl("episteme_space", "id");
                String spaceRes = DslAdapterExecution.execute(
                        runtimeAdapter, spaceQuery, "s1", DslExecutionMode.RAW, new ArrayList<>());
                assertTrue(spaceRes.contains("sp-1"), spaceRes);
                assertFalse(spaceRes.contains("cust-1"), spaceRes);
            } finally {
                jdbc.execute("DROP SCHEMA IF EXISTS \"" + businessSchema + "\" CASCADE");
                jdbc.execute("DROP SCHEMA IF EXISTS \"" + epistemeSchema + "\" CASCADE");
            }
        }
    }

    private static int tableCount(JdbcTemplate jdbc, String schemaName, String tableName) {
        return jdbc.queryForObject(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = ? AND table_name = ?",
                Integer.class, schemaName, tableName);
    }

    private static String dsl(String className, String field) {
        var obj = JSONObject.of("class", className, "variable", "v0");
        var step = JSONObject.of(
                "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(obj)))),
                "output", JSONObject.of("to_user", true, "fields",
                        JSONArray.of(JSONObject.of("variable", "v0", "field", field, "as", field))));
        return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
    }
}
