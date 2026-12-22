package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.*;
import io.ontomato.dataengine.episteme.EpistemeStartupReconciler;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.RailDefaults;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;
import io.ontomato.dataengine.service.SubjectValueResolver;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.controller.BusinessConfigController;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.impl.ActionServiceImpl;
import io.ontomato.dataengine.service.impl.AdminServiceImpl;
import io.ontomato.dataengine.service.impl.FunctionServiceImpl;
import io.ontomato.dataengine.service.impl.KnowledgeServiceImpl;
import io.ontomato.dataengine.service.impl.MetricViewServiceImpl;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService.ImportRequest;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService.ImportResult;
import io.ontomato.dataengine.service.sys.impl.DomainConfigPackage.Refusal;
import io.ontomato.dataengine.service.vector.VectorRebuildService;
import io.ontomato.dataengine.service.vector.VectorRebuildStatus;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.sql.Timestamp;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class DomainConfigImportServicePostgresTest {
    private static final String DOMAIN = "target";
    private static final String ADMIN = "administrator";
    private static final String POLICY = "saved-policy";
    private static final String MGMT_OP = "settings.general.read";
    private static final String PYTHON_CODE = "# ontomato-python:2\nprint('ok')";
    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private final ObjectMapper json = new ObjectMapper();
    private final User actor = mock(User.class);
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;
    private io.ontomato.dataengine.applications.ApplicationCatalog applicationCatalog;
    private DomainConfigImportService imports;
    private OrganizationSvcImpl organizations;
    private UserSvcImpl users;
    private PostPermissionSvcImpl dataPermissions;
    private EpistemeStartupReconciler episteme;

    @BeforeEach
    void open() throws Exception {
        jdbc = database.open();
        String schema = jdbc.queryForObject("SELECT current_schema()", String.class);
        var properties = new Properties();
        properties.setProperty("currentSchema", schema + ",public");
        database.dataSource().setConnectionProperties(properties);
        jdbc.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public");
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
        for (Class<? extends Entity> entity : List.of(SysDomain.class, SysUser.class, SysDomainMembership.class,
                SysRole.class, SysPost.class, SysRolePostRlt.class, SysRoleUserRlt.class, SysOrgUnit.class,
                SysOrgMembership.class, SysOrgPosition.class, SysOrgPositionAssignment.class, SysOrgRoleGrant.class,
                SysOrgGrantScope.class, SysUserPermissionAttr.class, SysPermissionAttrSource.class, SysDataPermission.class, SysApiKey.class))
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        jdbc.execute("CREATE TABLE business_config (id varchar PRIMARY KEY, content text)");
        jdbc.execute("CREATE TABLE sys_application (id varchar(128) PRIMARY KEY, domain_id varchar(128), kind varchar(16))");
        RailDefaults.ensureTable(jdbc);
        io.ontomato.dataengine.productstorage.GovernedProductStorageSchema.ensureTables(jdbc);
        new org.springframework.jdbc.datasource.init.ResourceDatabasePopulator(
                new org.springframework.core.io.ClassPathResource("triggers.sql")).execute(database.dataSource());

        var jsonRuleDao = new JSONRuleDao();
        ReflectionTestUtils.setField(jsonRuleDao, "jdbcTemplate", jdbc);
        jsonRuleDao.initIndex();
        var admin = new AdminServiceImpl();
        ReflectionTestUtils.setField(admin, "jsonRuleDao", jsonRuleDao);

        var functionDao = FunctionDao.fromJdbc(jdbc);
        functionDao.initIndex();
        var functions = new FunctionServiceImpl();
        ReflectionTestUtils.setField(functions, "adminService", admin);
        ReflectionTestUtils.setField(functions, "functionDao", functionDao);

        var actionDao = new ActionDao();
        ReflectionTestUtils.setField(actionDao, "jdbcTemplate", jdbc);

        ReflectionTestUtils.setField(actionDao, "admin", admin);
        ReflectionTestUtils.setField(actionDao, "functions", functionDao);
        actionDao.initIndex();
        var langService = mock(LangService.class);
        when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
        ReflectionTestUtils.setField(admin, "langService", langService);
        var interfaceAdapter = mock(DataAdapter.class);
        when(interfaceAdapter.supportsInterfaceReads()).thenReturn(true);
        var adapters = mock(DataAdapterRegistry.class);
        when(adapters.create(any(BusinessConfig.class), anyMap())).thenReturn(interfaceAdapter);
        ReflectionTestUtils.setField(admin, "dataAdapterRegistry", adapters);
        var businessConfig = mock(BusinessConfig.class);
        when(businessConfig.getDataAdapter()).thenReturn("postgresql");
        var businessConfigs = mock(BusinessConfigService.class);
        when(businessConfigs.get(anyString())).thenReturn(businessConfig);
        ReflectionTestUtils.setField(admin, "businessConfigService", businessConfigs);
        var actions = new ActionServiceImpl(new io.ontomato.dataengine.service.authorization.DomainCoauthorValidator(
                new MemberPrincipalDirectory(jdbc)));
        ReflectionTestUtils.setField(actions, "actionDao", actionDao);
        ReflectionTestUtils.setField(actions, "functionDao", functionDao);
        ReflectionTestUtils.setField(actions, "langService", langService);

        var metricSchemaClass = Class.forName("io.ontomato.dataengine.dao.MetricViewSchema");
        var metricSchemaCtor = metricSchemaClass.getDeclaredConstructor(JdbcTemplate.class);
        metricSchemaCtor.setAccessible(true);
        var metricSchema = metricSchemaCtor.newInstance(jdbc);
        var initMetricSchema = metricSchemaClass.getDeclaredMethod("initialize");
        initMetricSchema.setAccessible(true);
        initMetricSchema.invoke(metricSchema);
        var metricViewDao = new MetricViewDao();
        ReflectionTestUtils.setField(metricViewDao, "jdbcTemplate", jdbc);

        var subjectLookup = mock(MemberSubjectAttributeLookup.class);
        when(subjectLookup.supportedAccountFields()).thenReturn(List.of("id", "loginCode", "userName"));
        var metrics = new MetricViewServiceImpl();
        ReflectionTestUtils.setField(metrics, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(metrics, "functionDao", functionDao);
        ReflectionTestUtils.setField(metrics, "adminService", admin);
        ReflectionTestUtils.setField(metrics, "subjectValues", new SubjectValueResolver(subjectLookup));
        ReflectionTestUtils.setField(metrics, "langService", langService);

        var knowledgeDao = new KnowledgeDao();
        ReflectionTestUtils.setField(knowledgeDao, "jdbcTemplate", jdbc);
        knowledgeDao.initIndex();
        var knowledge = new KnowledgeServiceImpl();
        ReflectionTestUtils.setField(knowledge, "knowledgeDao", knowledgeDao);

        jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", DOMAIN);
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES (?, ?, ?, 1, 1)",
                ADMIN, ADMIN, ADMIN);
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('admin-member', ?, ?, 1)", ADMIN, DOMAIN);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('admin-role', ?, 'Admin', 1)", DOMAIN);
        jdbc.update("INSERT INTO sys_role_user_rlt(id, user_id, role_id) VALUES ('admin-link', ?, 'admin-role')", ADMIN);

        var roleDao = new SysRoleDaoJdbcImpl(jdbc);
        var postDao = new SysPostDaoJdbcImpl(jdbc);
        var rolePosts = new SysRolePostRltDaoJdbcImpl(jdbc);
        var roleUsers = new SysRoleUserRltDaoJdbcImpl(jdbc);
        var userDao = new SysUserDaoJdbcImpl(jdbc);
        var membershipDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        var memberships = new DomainMembershipSvc(membershipDao, new SysDomainDaoJdbcImpl(jdbc), userDao);
        var domainPolicy = new DomainMemberPolicy(jdbc);
        var postSvc = new PostSvcImpl(postDao, null, rolePosts, domainPolicy);
        new AuthorizationSchemaUpgrade(jdbc, roleDao, postSvc, rolePosts).run();
        jdbc.update("INSERT INTO sys_post(id, domain_id, post_name, post_type) VALUES (?, ?, 'Saved policy', ?)", POLICY, DOMAIN, PolicyTypes.OBJECT);
        var managementOps = new ManagementOperations(List.of(new ObjectSave(), new BusinessConfigController.Operations()));
        var authorizationStore = new JdbcAuthorizationStore(jdbc, domainPolicy);
        var authorization = new AuthorizationPolicies(authorizationStore, managementOps, null, actionDao, admin);
        var vectors = mock(VectorRebuildService.class);
        var ready = new VectorRebuildStatus();
        ready.setState(VectorRebuildStatus.State.READY);
        when(vectors.status(anyString())).thenReturn(ready);
        when(actor.getDomainId()).thenReturn(DOMAIN);
        when(actor.getId()).thenReturn(ADMIN);

        var attrDao = new SysUserPermissionAttrDaoJdbcImpl(jdbc);
        organizations = new OrganizationSvcImpl(
                new SysOrgUnitDaoJdbcImpl(jdbc), new SysOrgMembershipDaoJdbcImpl(jdbc),
                new SysOrgPositionDaoJdbcImpl(jdbc), new SysOrgPositionAssignmentDaoJdbcImpl(jdbc),
                new SysOrgRoleGrantDaoJdbcImpl(jdbc), attrDao, new SysOrgGrantScopeDaoJdbcImpl(jdbc),
                userDao, roleDao, memberships, transactions, jdbc);
        var roles = new RoleSvcImpl(userDao, roleDao, roleUsers, rolePosts, postDao,
                new SysOrgRoleGrantDaoJdbcImpl(jdbc), memberships, membershipDao);
        var attributeSources = new PermissionAttributeSources(new SysPermissionAttrSourceDaoJdbcImpl(jdbc), attrDao,
                admin, mock(io.ontomato.dataengine.service.DslService.class), transactions, null);
        users = new UserSvcImpl(userDao, roles, attrDao, organizations, memberships, membershipDao,
                new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc, mock(io.ontomato.dataengine.service.PlatformEvents.class),
                GovernanceProviders.noop(), mock(io.ontomato.dataengine.schedules.TaskStore.class), attributeSources);
        var rowPermissions = new ParameterizedRowPermissionSvc(admin, userDao, memberships, organizations,
                new MemberSubjectAttributeLookup(userDao, users, organizations, attributeSources));
        dataPermissions = new PostPermissionSvcImpl(postDao, new SysDataPermissionDaoJdbcImpl(jdbc), rowPermissions);

        applicationCatalog = mock(io.ontomato.dataengine.applications.ApplicationCatalog.class);
        ReflectionTestUtils.setField(authorizationStore, "applications", applicationCatalog);
        var products = mock(GovernedProductStorageService.class);
        when(products.registered(anyString(), any(), anyString())).thenAnswer(call -> {
            ProductStorageTypes.Kind kind = call.getArgument(1);
            String key = call.getArgument(2);
            return ((kind == ProductStorageTypes.Kind.PANEL || kind == ProductStorageTypes.Kind.PROJECTION)
                    && BuiltinProductIds.isValid(key))
                    || (kind == ProductStorageTypes.Kind.AGENT && OntologyAgentStore.RETRIEVER.equals(key));
        });
        ReflectionTestUtils.setField(authorizationStore, "products", products);
        episteme = mock(EpistemeStartupReconciler.class);
        imports = new DomainConfigImportService(jdbc, transactions, json, users, functions, metrics, vectors,
                mock(OntologyScheduleReferences.class), authorization, admin, actions, knowledge, organizations,
                new PostSvcImpl(postDao, dataPermissions, rolePosts, domainPolicy), roles, dataPermissions,
                products, episteme, null, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
        // The rail defaults store writes through this test's database; preset lookups are not reached by these packages.
        var railDefaults = mock(RailDefaults.class, org.mockito.Mockito.CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(railDefaults, "jdbc", jdbc);
        ReflectionTestUtils.setField(imports, "railDefaults", railDefaults);
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void restoresStoredKnowledgeAndGrantsAndReportsAMissingRetainedAsset() throws Exception {
        jdbc.update("INSERT INTO function(id, domain_id, name, operation) VALUES ('product', ?, 'Product function', ?)",
                DOMAIN, Function.OPERATION_PRODUCT);
        jdbc.update("INSERT INTO metric_view(id, domain_id, name, status, workflow_source) VALUES ('workflow-metric', ?, 'Metric', 'PUBLISHED', '{}'::jsonb)", DOMAIN);
        insertGrant(DOMAIN, POLICY, "METRIC", "workflow-metric", "USE", "null");
        insertGrant(DOMAIN, POLICY, "READ_FUNCTION", "product", "USE", "null");
        jdbc.update("INSERT INTO sys_post(id, domain_id, post_name, post_type) VALUES ('removed-policy', ?, 'Delete me', ?)",
                DOMAIN, PolicyTypes.OBJECT);
        var bundle = backup();
        assertTrue(tables(bundle).withArray("object_policy_grant").get(0).path("retained_asset_target").booleanValue());
        assertEquals(0, bundle.path("excluded").path("object_policy_grant").intValue());
        var release = imports.snapshot(DOMAIN, "release");
        assertEquals(2, release.path("excluded").path("object_policy_grant").intValue());
        assertTrue(release.path("tables").path("object_policy_grant").isEmpty());

        jdbc.update("DELETE FROM metric_view WHERE id = 'workflow-metric'");
        jdbc.update("DELETE FROM object_policy_grant WHERE target_key = 'workflow-metric'");
        tables(bundle).withArray("sys_post").remove(indexOfPolicy(bundle, "removed-policy"));
        var knowledge = addKnowledge(bundle, "saved-knowledge", 1);
        knowledge.put("knowledge_text", "  ").put("knowledge_tags", "[null,\"\"]");
        var units = tables(bundle).withArray("sys_org_unit");
        units.addObject().put("id", "child").put("domain_id", DOMAIN).put("parent_id", "root")
                .put("name", "Child").put("code", "child").putNull("create_time");
        units.addObject().put("id", "root").put("domain_id", DOMAIN).put("parent_id", "0")
                .put("name", "Root").put("code", "root").put("create_time", "2026-11-30T12:00:00.123456");
        var beforePreflight = backup().path("tables");
        preflight(bundle);
        assertEquals(beforePreflight, backup().path("tables"));
        ImportResult result = replace(bundle);
        assertEquals(1, result.counts().get("knowledgeindex"));
        assertEquals(2, result.counts().get("sys_org_unit"));
        assertEquals("root", jdbc.queryForObject("SELECT parent_id FROM sys_org_unit WHERE id = 'child'", String.class));
        assertNull(jdbc.queryForObject("SELECT create_time FROM sys_org_unit WHERE id = 'child'", Timestamp.class));
        assertEquals(Timestamp.valueOf("2026-11-30 12:00:00.123456"),
                jdbc.queryForObject("SELECT create_time FROM sys_org_unit WHERE id = 'root'", Timestamp.class));
        assertEquals(List.of(new DomainConfigImportService.IdMapping("saved-knowledge", "saved-knowledge")),
                result.idMap().get("knowledgeindex"));
        assertEquals(1, result.authorizationChanges().preservedGrants());
        var skipped = result.authorizationChanges().skippedGrants().getFirst();
        assertEquals("object_policy_grant", skipped.table());
        assertEquals(1, skipped.row());
        assertEquals(POLICY, skipped.policyId());
        assertEquals("workflow-metric", skipped.targetKey());
        assertEquals(1L, count("object_policy_grant"));
        assertEquals("  ", jdbc.queryForObject("SELECT knowledge_text FROM knowledgeindex", String.class));
        assertEquals(Timestamp.valueOf("2026-11-30 12:00:00.123456"),
                jdbc.queryForObject("SELECT modify_time FROM knowledgeindex", Timestamp.class));
        assertEquals("[1,2]", jdbc.queryForObject("SELECT knowledge_vector::text FROM knowledgeindex", String.class));
        assertEquals(json.readTree("[null,\"\"]"),
                json.readTree(jdbc.queryForObject("SELECT knowledge_tags FROM knowledgeindex", String.class)));
    }

    @Test
    void privateMetricFunctionAndBindingStayInPlaceAcrossPackageReplacement() throws Exception {
        jdbc.update("""
                INSERT INTO function(id, domain_id, created_by, operation, published, scope)
                VALUES ('private-function', ?, 'owner', 'OPERATION_READ', FALSE, 'personal')
                """, DOMAIN);
        jdbc.update("""
                INSERT INTO metric_view(id, domain_id, created_by, function_id, status, scope)
                VALUES ('private-metric', ?, 'owner', 'private-function', 'PUBLISHED', 'personal')
                """, DOMAIN);
        jdbc.update("""
                INSERT INTO metric_view_binding(id, metric_view_id, parameters)
                VALUES ('private-binding', 'private-metric', '{"warehouse":"A"}'::jsonb)
                """);
        insertGrant(DOMAIN, POLICY, "METRIC", "private-metric", "USE", "null");
        insertGrant(DOMAIN, POLICY, "READ_FUNCTION", "private-function", "USE", "null");
        var bundle = backup();
        assertEquals(0, bundle.path("excluded").path("metric_view").intValue());
        assertTrue(tables(bundle).withArray("object_policy_grant").isEmpty());
        assertTrue(tables(bundle).withArray("function").isEmpty());
        assertTrue(tables(bundle).withArray("metric_view").isEmpty());
        assertTrue(tables(bundle).withArray("metric_view_binding").isEmpty());

        replace(bundle);
        assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM function WHERE id = 'private-function'", Integer.class));
        assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM metric_view WHERE id = 'private-metric'", Integer.class));
        assertEquals("A", jdbc.queryForObject(
                "SELECT parameters->>'warehouse' FROM metric_view_binding WHERE id = 'private-binding'", String.class));
    }

    @Test
    void rejectsAnUnmarkedMissingPackageTarget() throws Exception {
        var bundle = backup();
        tables(bundle).withArray("object_policy_grant").addObject().put("domain_id", DOMAIN).put("policy_id", POLICY)
                .put("target_kind", "METRIC").put("target_key", "missing").put("verb", "USE").putNull("scope");
        var preflightRefusal = assertThrows(Refusal.class, () -> preflight(bundle));
        var refusal = assertThrows(Refusal.class, () -> replace(bundle));
        assertEquals(preflightRefusal.getMessage(), refusal.getMessage());
        assertTrue(refusal.getMessage().contains("object_policy_grant row 1: no matching package definition"));
        assertEquals(0L, count("object_policy_grant"));
    }

    @Test
    void rollsBackEarlierOwnerWritesAndDeletesOnASecondRowRefusal() throws Exception {
        jdbc.update("INSERT INTO knowledgeindex(knowledge_id, domain_id, status, creator_type, knowledge_text)"
                + " VALUES ('original', ?, 1, 0, 'original')", DOMAIN);
        var bundle = backup();
        tables(bundle).withArray("knowledgeindex").removeAll();
        addKnowledge(bundle, "valid", 1);
        addKnowledge(bundle, "invalid", 99);
        var preflightRefusal = assertThrows(Refusal.class, () -> preflight(bundle));
        assertEquals(List.of("original"), jdbc.queryForList("SELECT knowledge_id FROM knowledgeindex", String.class));
        var refusal = assertThrows(Refusal.class, () -> replace(bundle));
        assertEquals(preflightRefusal.getMessage(), refusal.getMessage());
        assertTrue(refusal.getMessage().contains("knowledgeindex row 2"));
        assertEquals(List.of("original"), jdbc.queryForList("SELECT knowledge_id FROM knowledgeindex", String.class));
        assertEquals(1L, count("sys_role_user_rlt"));
    }

    @Test
    void fieldPermissionRefusalIdentifiesThePackageRowAndRollsBack() throws Exception {
        jdbc.update("INSERT INTO sys_post(id, domain_id, post_name, post_type) VALUES ('data-policy', ?, 'Data', ?)",
                DOMAIN, PolicyTypes.BUSINESS_DATA);
        String stored = "{\"name\":1}";
        jdbc.update("""
                INSERT INTO sys_data_permission(id, post_id, class_name, data_type, permission)
                VALUES ('field-permission', 'data-policy', '/Employee', 2, ?)
                """, stored);
        var expectedTables = backup().path("tables");
        var reasons = List.of("Invalid field permission level 9", "not a valid JSON object");
        var invalid = List.of("{\"name\":9}", "[1,2]");
        for (int i = 0; i < invalid.size(); i++) {
            String input = invalid.get(i);
            var ordinary = new SysDataPermission();
            ordinary.setPostId("data-policy");
            ordinary.setClassName("/Employee");
            ordinary.setDataType(2);
            ordinary.setPermission(input);
            assertThrows(OwnerRefusal.class, () -> dataPermissions.saveOrUpdateDataPermission(ordinary, DOMAIN));

            var bundle = backup();
            ((ObjectNode) tables(bundle).path("sys_data_permission").get(0)).put("permission", input);
            var preflightRefusal = assertThrows(Refusal.class, () -> preflight(bundle));
            assertEquals(expectedTables, backup().path("tables"));
            var refusal = assertThrows(Refusal.class, () -> replace(bundle));

            assertEquals(preflightRefusal.getMessage(), refusal.getMessage());
            assertTrue(refusal.getMessage().contains("sys_data_permission row 1"), refusal::getMessage);
            assertTrue(refusal.getMessage().contains(reasons.get(i)), refusal::getMessage);
            assertEquals(expectedTables, backup().path("tables"));
        }
    }

    @Test
    void preflightAndImportShareOwnerValidationAcrossAllTablesAndMembers() throws Exception {
        seedFullDomainFixture();
        var validBundle = backup();
        var baselineTables = validBundle.path("tables").deepCopy();
        long baselineUsers = count("sys_user");
        long baselineMemberships = count("sys_domain_membership");

        // 1. Valid 21-table package passes preflight without mutating the database, and then passes import.
        preflight(validBundle);
        assertEquals(baselineTables, backup().path("tables"));
        assertEquals(baselineUsers, count("sys_user"));
        assertEquals(baselineMemberships, count("sys_domain_membership"));
        ImportResult imported = replace(validBundle);
        for (var table : DomainDataTable.CONFIG_PACKAGE_TABLES) {
            assertTrue(imported.counts().getOrDefault(table.key(), 0) >= 1, "Expected >=1 row for " + table.key());
        }

        // 2. All 21 tables + users: every owner-refused row fails preflight and replace identically without DB mutation.
        assertParityRefusal("json_rule", "json_rule row 1", "must be of type varchar", bundle ->
                ((ObjectNode) tables(bundle).path("json_rule").get(0)).put("content", """
                        {"classDef":[{"className":"Employee","attrs":[
                          {"name":"id","type":"int","enable":true,"primaryKey":true},
                          {"name":"name","type":"varchar","enable":true,"primaryKey":false}
                        ]}]}
                        """));

        assertParityRefusal("function", "function row 1", "Function.operation: expected OPERATION_READ or OPERATION_WRITE", bundle ->
                ((ObjectNode) tables(bundle).path("function").get(0)).put("operation", "INVALID_OP"));

        assertParityRefusal("action", "action row 1", "ACTION_STATUS_INVALID", bundle ->
                ((ObjectNode) tables(bundle).path("action").get(0)).put("status", "BROKEN_STATUS"));

        assertParityRefusal("metric_view", "metric_view row 1", "METRIC_VIEW_FUNCTION_INVALID", bundle ->
                ((ObjectNode) tables(bundle).path("metric_view").get(0)).put("function_id", "fn-write"));

        assertParityRefusal("metric_view_binding", "metric_view_binding row 1", "METRIC_VIEW_BINDING_INVALID", bundle ->
                ((ObjectNode) tables(bundle).path("metric_view_binding").get(0)).put("name", "   "));

        assertParityRefusal("knowledgeindex", "knowledgeindex row 1", "KNOWLEDGE_STATUS_INVALID", bundle ->
                ((ObjectNode) tables(bundle).path("knowledgeindex").get(0)).put("status", 99));

        // Exact scenario from requirement-17467063: duplicate sibling policy name under the same parent_id.
        int duplicatePolicyRow = tables(validBundle).withArray("sys_post").size() + 1;
        assertParityRefusal("sys_post", "sys_post row " + duplicatePolicyRow, "DOMAIN_CONFIG_ROW_INVALID", bundle ->
                tables(bundle).withArray("sys_post").addObject()
                        .put("id", "dup-policy")
                        .put("domain_id", DOMAIN)
                        .put("parent_id", "0")
                        .put("post_name", "Saved policy")
                        .put("post_type", PolicyTypes.OBJECT)
                        .put("full_data", 0));

        int duplicateRoleRow = tables(validBundle).withArray("sys_role").size() + 1;
        assertParityRefusal("sys_role", "sys_role row " + duplicateRoleRow, "DOMAIN_CONFIG_ROW_INVALID", bundle ->
                tables(bundle).withArray("sys_role").addObject()
                        .put("id", "dup-role")
                        .put("domain_id", DOMAIN)
                        .put("role_name", "Analyst")
                        .put("role_type", 0));

        assertParityRefusal("sys_org_unit", "sys_org_unit row 3", "Each domain can maintain only one organization tree", bundle ->
                tables(bundle).withArray("sys_org_unit").addObject()
                        .put("id", "second-root")
                        .put("domain_id", DOMAIN)
                        .put("parent_id", "0")
                        .put("name", "Second Root")
                        .put("code", "second-root"));

        assertParityRefusal("sys_org_membership", "sys_org_membership row 1", "Organization membership locked must be 0 or 1", bundle ->
                ((ObjectNode) tables(bundle).path("sys_org_membership").get(0)).put("locked", 2));

        assertParityRefusal("sys_org_position", "sys_org_position row 1", "position.name", bundle ->
                ((ObjectNode) tables(bundle).path("sys_org_position").get(0)).put("name", ""));

        assertParityRefusal("sys_org_position_assignment", "sys_org_position_assignment row 2", "do not belong to organization", bundle ->
                tables(bundle).withArray("sys_org_position_assignment").addObject()
                        .put("id", "bad-assignment")
                        .put("domain_id", DOMAIN)
                        .put("position_id", "pos-root")
                        .put("user_id", ADMIN));

        String reservedRoleId = jdbc.queryForObject(
                "SELECT id FROM sys_role WHERE domain_id = ? AND role_type = ?", String.class, DOMAIN, DomainMemberPolicy.ROLE_TYPE);
        assertParityRefusal("sys_org_role_grant", "sys_org_role_grant row 2", "ROLE_DOMAIN_MEMBER_PROTECTED", bundle ->
                tables(bundle).withArray("sys_org_role_grant").addObject()
                        .put("id", "bad-org-role-grant")
                        .put("domain_id", DOMAIN)
                        .put("grant_type", "organization")
                        .put("source_id", "org-root")
                        .put("role_id", reservedRoleId));

        assertParityRefusal("sys_org_grant_scope", "sys_org_grant_scope row 2", "Invalid shared data scope", bundle ->
                tables(bundle).withArray("sys_org_grant_scope").addObject()
                        .put("id", "bad-org-scope")
                        .put("domain_id", DOMAIN)
                        .put("grant_type", "organization")
                        .put("source_id", "org-root")
                        .put("scope_type", "self_organization")
                        .put("target_id", "org-root")
                        .putNull("user_id"));

        assertParityRefusal("sys_user_permission_attr", "sys_user_permission_attr row 1", "USER_ATTR_NAME_RESERVED", bundle ->
                ((ObjectNode) tables(bundle).path("sys_user_permission_attr").get(0)).put("attr_name", "id"));

        assertParityRefusal("sys_permission_attr_source", "sys_permission_attr_source row 1",
                "Field missing does not exist in data class Employee", bundle ->
                ((ObjectNode) tables(bundle).path("sys_permission_attr_source").get(0)).put("value_field", "missing"));

        // A name is either stored on members or derived, never both.
        assertParityRefusal("sys_permission_attr_source", "sys_permission_attr_source row 1",
                "members still store values under user attribute region", bundle ->
                ((ObjectNode) tables(bundle).path("sys_permission_attr_source").get(0)).put("attr_name", "region"));

        assertParityRefusal("sys_data_permission", "sys_data_permission row 1", "Invalid field permission level 9", bundle ->
                ((ObjectNode) tables(bundle).path("sys_data_permission").get(0)).put("permission", "{\"name\":9}"));

        assertParityRefusal("management_policy_operation", "management_policy_operation row 1", "Unknown management operation", bundle ->
                ((ObjectNode) tables(bundle).path("management_policy_operation").get(0)).put("operation_id", "unknown.operation"));

        // The reserved domain member policy rejects EDIT, and unpublished actions reject EXECUTE.
        String reservedPolicyId = jdbc.queryForObject("""
                SELECT rp.post_id FROM sys_role_post_rlt rp JOIN sys_role r ON r.id = rp.role_id
                WHERE r.domain_id = ? AND r.role_type = ? AND rp.post_type = ?
                """, String.class, DOMAIN, DomainMemberPolicy.ROLE_TYPE, PolicyTypes.OBJECT);
        int badObjectGrantRow = tables(validBundle).withArray("object_policy_grant").size() + 1;
        assertParityRefusal("object_policy_grant (domain_member EDIT)", "object_policy_grant row " + badObjectGrantRow,
                "The default domain policy cannot grant VIEW or EDIT.", bundle ->
                        tables(bundle).withArray("object_policy_grant").addObject()
                                .put("domain_id", DOMAIN)
                                .put("policy_id", reservedPolicyId)
                                .put("target_kind", "METRIC")
                                .put("target_key", "metric-1")
                                .put("verb", "EDIT")
                                .putNull("scope"));
        assertParityRefusal("object_policy_grant (unpublished ACTION EXECUTE)", "object_policy_grant row 1",
                "The action must be published.", bundle ->
                        ((ObjectNode) tables(bundle).path("action").get(0)).put("status", Action.STATUS_PENDING_REVIEW));

        int badRolePostRow = tables(validBundle).withArray("sys_role_post_rlt").size() + 1;
        assertParityRefusal("sys_role_post_rlt", "sys_role_post_rlt row " + badRolePostRow, "DOMAIN_CONFIG_ROW_INVALID", bundle ->
                tables(bundle).withArray("sys_role_post_rlt").addObject()
                        .put("id", "bad-role-post")
                        .put("role_id", "analyst-role")
                        .put("post_id", "mgmt-policy")
                        .put("post_type", PolicyTypes.OBJECT));

        int badRoleUserRow = tables(validBundle).withArray("sys_role_user_rlt").size() + 1;
        assertParityRefusal("sys_role_user_rlt", "sys_role_user_rlt row " + badRoleUserRow, "DOMAIN_CONFIG_ROW_INVALID", bundle ->
                tables(bundle).withArray("sys_role_user_rlt").addObject()
                        .put("id", "bad-role-user")
                        .put("role_id", reservedRoleId)
                        .put("user_id", "alice-id"));

        assertParityRefusal("domain_rail_default", "domain_rail_default row 1", "Invalid rail default reference", bundle ->
                ((ObjectNode) tables(bundle).path("domain_rail_default").get(0)).putArray("items").addObject()
                        .put("kind", "dashboard").put("id", "dashboards"));

        // users: built-in superAdmin cannot be imported as a member.
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES (?, 'superAdmin', 'Super', 1, 1)",
                io.ontomato.dataengine.util.SystemUtils.SUPER_ADMIN);
        int badUserRow = validBundle.withArray("users").size() + 1;
        assertParityRefusal("users", "users row " + badUserRow, "built-in system account", bundle ->
                bundle.withArray("users").addObject()
                        .put("id", "source-super")
                        .put("loginCode", "superAdmin")
                        .put("userName", "Super")
                        .put("isAdmin", 0));

        // 3. Cross-domain release mode: preflight rejects duplicate sibling policy & rolls back brand-new user creation.
        var releaseBundle = makeReleaseBundleFrom(validBundle, "source-domain");
        releaseBundle.withArray("users").addObject()
                .put("id", "src-bob").put("loginCode", "bob-new").put("userName", "Bob").put("isAdmin", 0);
        var dupRelease = releaseBundle.deepCopy();
        int dupReleaseRow = tables(dupRelease).withArray("sys_post").size() + 1;
        tables(dupRelease).withArray("sys_post").addObject()
                .put("id", "src-dup-policy").put("domain_id", "source-domain").put("parent_id", "0")
                .put("post_name", "Saved policy").put("post_type", PolicyTypes.OBJECT).put("full_data", 0);
        var preDup = assertThrows(Refusal.class, () -> preflight(dupRelease));
        var impDup = assertThrows(Refusal.class, () -> replace(dupRelease));
        assertTrue(preDup.getMessage().contains("sys_post row " + dupReleaseRow), preDup::getMessage);
        assertTrue(preDup.getMessage().contains("DOMAIN_CONFIG_ROW_INVALID"), preDup::getMessage);
        assertTrue(impDup.getMessage().contains("sys_post row " + dupReleaseRow), impDup::getMessage);
        for (var refusal : List.of(preDup, impDup)) {
            // Release imports give policies new ids, so the refusal names the policies by name, type and package id.
            assertTrue(refusal.getMessage().contains("Duplicate policy name 'Saved policy' for policy type 3 (entry-and-object)"
                    + " across package policies [" + POLICY + ", src-dup-policy]"), refusal::getMessage);
            assertFalse(refusal.getMessage().matches("(?s).*[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-.*"), refusal::getMessage);
        }
        assertEquals(0L, jdbc.queryForObject("SELECT count(*) FROM sys_user WHERE login_code = 'bob-new'", Long.class));

        // Valid release bundle with brand-new user: preflight passes with zero DB writes (bob-new NOT persisted), then replace succeeds.
        var beforeReleasePreflight = backup().path("tables");
        preflight(releaseBundle);
        assertEquals(0L, jdbc.queryForObject("SELECT count(*) FROM sys_user WHERE login_code = 'bob-new'", Long.class));
        assertEquals(beforeReleasePreflight, backup().path("tables"));
        ImportResult releaseResult = replace(releaseBundle);
        assertEquals(1L, jdbc.queryForObject("SELECT count(*) FROM sys_user WHERE login_code = 'bob-new'", Long.class));
        assertTrue(releaseResult.counts().get("sys_post") >= 4);
    }

    @Test
    void releaseSnapshotFiltersNonMigratedObjectGrantsAndImportsCleanlyWithoutRelaxingPreflight() throws Exception {
        String source = "source";
        String sourceAdmin = "source-admin";
        String sourcePolicy = "source-policy";
        String sourceMemberPolicy = "source-member-policy";
        String builtinPanel = BuiltinProductIds.PREFIX + "ontology-objects";
        String builtinProjection = BuiltinProductIds.PREFIX + "ontology-projection";

        jdbc.update("INSERT INTO sys_application(id, domain_id, kind) VALUES ('ontology', NULL, 'builtin')");
        jdbc.update("INSERT INTO sys_application(id, domain_id, kind) VALUES ('custom-app', ?, 'panel')", source);

        jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", source);
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES (?, ?, ?, 1, 1)",
                sourceAdmin, sourceAdmin, sourceAdmin);
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('src-admin-member', ?, ?, 1)",
                sourceAdmin, source);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('src-admin-role', ?, 'Admin', 1)", source);
        jdbc.update("INSERT INTO sys_role_user_rlt(id, user_id, role_id) VALUES ('src-admin-link', ?, 'src-admin-role')", sourceAdmin);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('src-member-role', ?, ?, ?)",
                source, DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES (?, ?, '0', 'Member policy', ?, 0)",
                sourceMemberPolicy, source, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES ('src-member-link', 'src-member-role', ?, ?)",
                sourceMemberPolicy, PolicyTypes.OBJECT);
        insertMemberManagementPolicy(source, "src-member-role", "src-member-management");
        for (String operation : List.of(ObjectSave.TRIGGER, ObjectSave.AGENT)) {
            jdbc.update("INSERT INTO management_policy_operation(domain_id, policy_id, operation_id) VALUES (?, ?, ?)",
                    source, "src-member-management", operation);
        }
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES (?, ?, '0', 'Source policy', ?, 0)",
                sourcePolicy, source, PolicyTypes.OBJECT);

        jdbc.update("INSERT INTO json_rule(id, content) VALUES (?, ?)", source, """
                {"classDef":[{"className":"Employee","attrs":[
                  {"name":"id","type":"varchar","enable":true,"primaryKey":true},
                  {"name":"name","type":"varchar","enable":true,"primaryKey":false}
                ]}]}
                """);
        String filesJson = "[{\"path\":\"main.py\",\"content\":" + com.alibaba.fastjson2.JSON.toJSONString(PYTHON_CODE) + "}]";
        jdbc.update("""
                INSERT INTO "function"(id, name, origin, description, operation, parameters, return_def, files, domain_id, created_by, published, create_timestamp, modify_timestamp)
                VALUES ('src-fn-read', 'Read Employee', 'USER', 'Read', ?, '[{"name":"dept","type":"TYPE_STRING","required":false}]', '{"isVoid":false}', ?, ?, ?, true, 1000, 1000)
                """, Function.OPERATION_READ, filesJson, source, sourceAdmin);
        jdbc.update("""
                INSERT INTO "function"(id, name, origin, description, operation, parameters, return_def, files, domain_id, created_by, published, create_timestamp, modify_timestamp)
                VALUES ('src-fn-write', 'Write Employee', 'USER', 'Write', ?, '[{"name":"empId","type":"TYPE_STRING","required":true}]', '{"isVoid":true}', ?, ?, ?, true, 1000, 1000)
                """, Function.OPERATION_WRITE, filesJson, source, sourceAdmin);
        jdbc.update("INSERT INTO \"function\"(id, domain_id, name, operation) VALUES ('src-product-fn', ?, 'Product fn', ?)",
                source, Function.OPERATION_PRODUCT);
        jdbc.update("""
                INSERT INTO action(id, name, description, origin, function_id, status, target, domain_id, created_by, approval_mode, adopted, create_timestamp, modify_timestamp, brief, brief_vector)
                VALUES ('src-act-1', 'Update Employee', 'Desc', 'USER', 'src-fn-write', ?, '{"className":"Employee","keyParameter":"empId"}', ?, ?, 'auto', true, 1000, 1000, 'brief', '[1,2]'::vector)
                """, Action.STATUS_PUBLISHED, source, sourceAdmin);
        jdbc.update("""
                INSERT INTO metric_view(id, name, origin, type, function_id, description, status, match_questions, domain_id, created_by, adopted, previously_published, create_timestamp, modify_timestamp, brief, brief_vector)
                VALUES ('src-metric-pub', 'Employee Count', 'USER', 'GENERAL', 'src-fn-read', 'Count', ?, '["how many"]', ?, ?, true, true, 1000, 1000, 'brief', '[1,2]'::vector)
                """, MetricView.STATUS_PUBLISHED, source, sourceAdmin);
        jdbc.update("""
                INSERT INTO metric_view(id, name, origin, type, function_id, description, status, match_questions, domain_id, created_by, adopted, previously_published, create_timestamp, modify_timestamp)
                VALUES ('src-metric-draft', 'Draft Metric', 'USER', 'GENERAL', 'src-fn-read', 'Draft', ?, '["draft"]', ?, ?, false, false, 1000, 1000)
                """, MetricView.STATUS_PENDING_REVIEW, source, sourceAdmin);
        jdbc.update("INSERT INTO metric_view(id, domain_id, name, status, workflow_source) VALUES ('src-workflow-metric', ?, 'WF Metric', 'PUBLISHED', '{}'::jsonb)", source);

        // Eight object grants survive release export, alongside the two separate save operations.
        insertGrant(source, sourcePolicy, "ACTION", "src-act-1", "EXECUTE", "{\"kind\":\"all\"}");
        insertGrant(source, sourcePolicy, "METRIC", "src-metric-pub", "USE", "null");
        insertGrant(source, sourcePolicy, "READ_FUNCTION", "src-fn-read", "USE", "null");
        insertGrant(source, sourceMemberPolicy, "AGENT", OntologyAgentStore.RETRIEVER, "USE", "null");
        insertGrant(source, sourceMemberPolicy, "ENTRY", "ontology/ontology-objects", "ENTER", "null");
        insertGrant(source, sourcePolicy, "APPLICATION", "ontology", "EDIT", "null");
        insertGrant(source, sourcePolicy, "PANEL", builtinPanel, "USE", "null");
        insertGrant(source, sourcePolicy, "PROJECTION", builtinProjection, "USE", "null");

        // 10 grants referencing non-migrated domain-scoped objects (MUST be filtered as non_migrated_object_type).
        insertGrant(source, sourcePolicy, "AGENT", "source-preset-agent-uuid-1", "USE", "null");
        insertGrant(source, sourcePolicy, "AGENT", "source-preset-agent-uuid-2", "VIEW", "null");
        insertGrant(source, sourcePolicy, "TRIGGER", "source-trigger-1", "USE", "null");
        insertGrant(source, sourcePolicy, "WORKFLOW", "source-workflow-1", "EDIT", "null");
        insertGrant(source, sourcePolicy, "COMPONENT", "source-component-1", "USE", "null");
        insertGrant(source, sourcePolicy, "PANEL", "custom-panel-1", "USE", "null");
        insertGrant(source, sourcePolicy, "PROJECTION", "custom-projection-1", "USE", "null");
        insertGrant(source, sourcePolicy, "APPLICATION", "custom-app", "EDIT", "null");
        insertGrant(source, sourcePolicy, "ENTRY", "custom-app/home", "ENTER", "null");
        insertGrant(source, sourcePolicy, "ENTRY", "ontology", "ENTER", "null");

        // 2 retained-asset grants + 1 unpublished-metric grant.
        insertGrant(source, sourcePolicy, "METRIC", "src-workflow-metric", "USE", "null");
        insertGrant(source, sourcePolicy, "READ_FUNCTION", "src-product-fn", "USE", "null");
        insertGrant(source, sourcePolicy, "METRIC", "src-metric-draft", "USE", "null");

        var releaseEn = (ObjectNode) imports.snapshot(source, "release", Locale.ENGLISH);
        var releaseZh = (ObjectNode) imports.snapshot(source, "release", Locale.SIMPLIFIED_CHINESE);

        assertEquals(8, tables(releaseEn).withArray("object_policy_grant").size());
        var savedOperations = new LinkedHashSet<String>();
        for (JsonNode row : tables(releaseEn).withArray("management_policy_operation")) {
            savedOperations.add(row.path("operation_id").asText());
        }
        assertEquals(Set.of(ObjectSave.TRIGGER, ObjectSave.AGENT), savedOperations);
        Set<String> exportedKeys = new LinkedHashSet<>();
        for (JsonNode row : tables(releaseEn).withArray("object_policy_grant")) {
            assertFalse(row.has("excluded_reason"));
            exportedKeys.add(row.path("target_kind").asText() + ":" + row.path("target_key").asText() + ":" + row.path("verb").asText());
        }
        assertEquals(Set.of(
                "ACTION:src-act-1:EXECUTE",
                "METRIC:src-metric-pub:USE",
                "READ_FUNCTION:src-fn-read:USE",
                "AGENT:" + OntologyAgentStore.RETRIEVER + ":USE",
                "ENTRY:ontology/ontology-objects:ENTER",
                "APPLICATION:ontology:EDIT",
                "PANEL:" + builtinPanel + ":USE",
                "PROJECTION:" + builtinProjection + ":USE"), exportedKeys);

        var excludedEn = releaseEn.path("excluded");
        assertEquals(13, excludedEn.path("object_policy_grant").intValue());
        var detailsEn = excludedEn.path("object_policy_grant_details");
        assertEquals(3, detailsEn.size());
        assertEquals("non_migrated_object_type", detailsEn.get(0).path("reasonCode").asText());
        assertEquals(10, detailsEn.get(0).path("count").intValue());
        assertEquals(2, detailsEn.get(0).path("kinds").path("AGENT").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("TRIGGER").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("WORKFLOW").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("COMPONENT").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("PANEL").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("PROJECTION").intValue());
        assertEquals(1, detailsEn.get(0).path("kinds").path("APPLICATION").intValue());
        assertEquals(2, detailsEn.get(0).path("kinds").path("ENTRY").intValue());
        assertTrue(detailsEn.get(0).path("reason").asText().contains("Skipped 10 object grant(s)"));
        assertTrue(excludedEn.path("reason").asText().contains("Skipped 10 object grant(s)"));

        assertEquals("retained_asset", detailsEn.get(1).path("reasonCode").asText());
        assertEquals(2, detailsEn.get(1).path("count").intValue());
        assertEquals("unpublished_metric", detailsEn.get(2).path("reasonCode").asText());
        assertEquals(1, detailsEn.get(2).path("count").intValue());

        var detailsZh = releaseZh.path("excluded").path("object_policy_grant_details");
        assertTrue(detailsZh.get(0).path("reason").asText().contains("跳过 10 条指向不随域配置迁移的对象实例的授权"));
        assertTrue(releaseZh.path("excluded").path("reason").asText().contains("跳过 10 条"));

        // Backup snapshot keeps all 21 object grants untouched for same-domain restore.
        var sourceBackup = (ObjectNode) imports.snapshot(source, "backup", Locale.ENGLISH);
        assertEquals(21, tables(sourceBackup).withArray("object_policy_grant").size());
        assertEquals(0, sourceBackup.path("excluded").path("object_policy_grant").intValue());
        assertTrue(sourceBackup.path("excluded").path("object_policy_grant_details").isEmpty());

        // Simulate target domain's Java owner registrations (only global built-ins, never source-domain private objects).
        when(applicationCatalog.registeredEntryIds(DOMAIN, Set.of("ontology/ontology-objects")))
                .thenReturn(Set.of("ontology/ontology-objects"));
        when(applicationCatalog.registeredApplicationIds(DOMAIN, Set.of("ontology")))
                .thenReturn(Set.of("ontology"));

        // Raw release snapshot passes preflight and imports directly into the empty target domain.
        var beforeTarget = backup().path("tables");
        imports.preflight(new ImportRequest(DOMAIN, releaseEn, beforeTarget), actor, Locale.ENGLISH);
        assertEquals(beforeTarget, backup().path("tables"));
        ImportResult imported = imports.replace(new ImportRequest(DOMAIN, releaseEn, beforeTarget), actor, Locale.ENGLISH);
        assertEquals(8, imported.counts().get("object_policy_grant"));
        assertEquals(8L, jdbc.queryForObject("SELECT count(*) FROM object_policy_grant WHERE domain_id = ?", Long.class, DOMAIN));
        assertEquals(2, imported.counts().get("management_policy_operation"));
        assertEquals(Set.of(ObjectSave.TRIGGER, ObjectSave.AGENT), Set.copyOf(jdbc.queryForList(
                "SELECT operation_id FROM management_policy_operation WHERE domain_id = ?", String.class, DOMAIN)));

        // Preflight/import MUST NOT be relaxed: manually injecting source-domain AGENT or TRIGGER grants is still rejected.
        var withForeignAgent = releaseEn.deepCopy();
        tables(withForeignAgent).withArray("object_policy_grant").addObject()
                .put("domain_id", source).put("policy_id", sourcePolicy)
                .put("target_kind", "AGENT").put("target_key", "source-preset-agent-uuid-1")
                .put("verb", "USE").putNull("scope");
        var targetTablesNow = backup().get("tables");
        var agentPreflightErr = assertThrows(Refusal.class, () ->
                imports.preflight(new ImportRequest(DOMAIN, withForeignAgent, targetTablesNow), actor, Locale.ENGLISH));
        var agentReplaceErr = assertThrows(Refusal.class, () ->
                imports.replace(new ImportRequest(DOMAIN, withForeignAgent, targetTablesNow), actor, Locale.ENGLISH));
        assertEquals(agentPreflightErr.getMessage(), agentReplaceErr.getMessage());
        assertTrue(agentPreflightErr.getMessage().contains("no owner registration for AGENT, key source-preset-agent-uuid-1"),
                agentPreflightErr::getMessage);

        var withForeignTrigger = releaseEn.deepCopy();
        tables(withForeignTrigger).withArray("object_policy_grant").addObject()
                .put("domain_id", source).put("policy_id", sourcePolicy)
                .put("target_kind", "TRIGGER").put("target_key", "source-trigger-1")
                .put("verb", "USE").putNull("scope");
        var triggerPreflightErr = assertThrows(Refusal.class, () ->
                imports.preflight(new ImportRequest(DOMAIN, withForeignTrigger, targetTablesNow), actor, Locale.ENGLISH));
        assertTrue(triggerPreflightErr.getMessage().contains("no owner registration for TRIGGER, key source-trigger-1"),
                triggerPreflightErr::getMessage);
    }

    @Test
    void releaseImportRemapsInterfaceActionMappings() throws Exception {
        seedFullDomainFixture();
        jdbc.update("UPDATE json_rule SET content = ? WHERE id = ?", """
                {
                  "classDef": [{
                    "className": "Employee",
                    "attrs": [
                      {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                      {"name": "name", "type": "varchar", "enable": true, "primaryKey": false}
                    ]
                  }],
                  "relationship_rule": {},
                  "interfaceDefs": [
                    {
                      "name": "EmployeeWriter",
                      "attrs": [{"name": "id", "type": "varchar", "required": true}],
                      "relationships": [],
                      "actionDefs": [{
                        "name": "updateEmployee",
                        "required": true,
                        "parameters": [
                          {"name": "objectKey", "type": "TYPE_STRING"},
                          {"name": "empId", "type": "TYPE_STRING"}
                        ]
                      }]
                    },
                    {
                      "name": "EmployeeAuditor",
                      "attrs": [{"name": "id", "type": "varchar", "required": true}],
                      "relationships": [],
                      "actionDefs": [{
                        "name": "auditEmployee",
                        "required": true,
                        "parameters": [
                          {"name": "objectKey", "type": "TYPE_STRING"},
                          {"name": "empId", "type": "TYPE_STRING"}
                        ]
                      }]
                    }
                  ],
                  "interfaceImplementations": [
                    {
                      "interface": "EmployeeWriter",
                      "className": "Employee",
                      "attributes": {"id": "id"},
                      "relationships": {},
                      "actions": {"updateEmployee": "act-1"}
                    },
                    {
                      "interface": "EmployeeAuditor",
                      "className": "Employee",
                      "attributes": {"id": "id"},
                      "relationships": {},
                      "actions": {"auditEmployee": {"actionId": "act-1"}}
                    }
                  ]
                }
                """, DOMAIN);

        var release = makeReleaseBundleFrom(backup(), "source-domain");
        ImportResult result = replace(release);
        String mappedAction = result.idMap().get("action").stream()
                .filter(mapping -> "act-1".equals(mapping.from()))
                .map(DomainConfigImportService.IdMapping::to)
                .findFirst()
                .orElseThrow();
        assertNotEquals("act-1", mappedAction);

        JsonNode importedRule = json.readTree(jdbc.queryForObject(
                "SELECT content FROM json_rule WHERE id = ?", String.class, DOMAIN));
        JsonNode implementations = importedRule.path("interfaceImplementations");
        assertEquals(mappedAction, implementations.get(0).path("actions").path("updateEmployee").asText());
        assertEquals(mappedAction, implementations.get(1).path("actions").path("auditEmployee").path("actionId").asText());
        assertEquals(1L, jdbc.queryForObject("SELECT count(*) FROM action WHERE id = ? AND domain_id = ?",
                Long.class, mappedAction, DOMAIN));
        assertEquals(0L, jdbc.queryForObject("SELECT count(*) FROM action WHERE id = 'act-1' AND domain_id = ?",
                Long.class, DOMAIN));
    }

    private void insertGrant(String domain, String policyId, String kind, String key, String verb, String scopeJson) {
        jdbc.update("INSERT INTO object_policy_grant(domain_id, policy_id, target_kind, target_key, verb, scope) VALUES (?, ?, ?, ?, ?, ?::jsonb)",
                domain, policyId, kind, key, verb, scopeJson);
    }

    private void assertParityRefusal(String label, String expectedRowPrefix, String expectedReason,
            Consumer<ObjectNode> mutate) throws Exception {
        var beforeTables = backup().path("tables");
        long beforeUsers = count("sys_user");
        long beforeMemberships = count("sys_domain_membership");

        var bundleForPreflight = backup();
        mutate.accept(bundleForPreflight);
        var preflightError = assertThrows(Refusal.class, () -> preflight(bundleForPreflight),
                () -> "Preflight unexpectedly accepted invalid " + label);
        assertEquals(beforeTables, backup().path("tables"), "Preflight mutated tables on refusal for " + label);
        assertEquals(beforeUsers, count("sys_user"), "Preflight mutated sys_user on refusal for " + label);
        assertEquals(beforeMemberships, count("sys_domain_membership"), "Preflight mutated sys_domain_membership on refusal for " + label);

        var bundleForReplace = backup();
        mutate.accept(bundleForReplace);
        var replaceError = assertThrows(Refusal.class, () -> replace(bundleForReplace),
                () -> "Replace unexpectedly accepted invalid " + label);
        assertEquals(beforeTables, backup().path("tables"), "Replace mutated tables on refusal for " + label);
        assertEquals(beforeUsers, count("sys_user"), "Replace mutated sys_user on refusal for " + label);
        assertEquals(beforeMemberships, count("sys_domain_membership"), "Replace mutated sys_domain_membership on refusal for " + label);

        assertEquals(preflightError.getMessage(), replaceError.getMessage(),
                "Preflight and replace error messages diverged for " + label);
        assertTrue(preflightError.getMessage().contains(expectedRowPrefix),
                () -> label + " expected '" + expectedRowPrefix + "', got: " + preflightError.getMessage());
        assertTrue(preflightError.getMessage().contains(expectedReason),
                () -> label + " expected '" + expectedReason + "', got: " + preflightError.getMessage());
    }

    private void seedFullDomainFixture() {
        jdbc.update("INSERT INTO domain_rail_default(domain_id, items) VALUES (?, ?::jsonb)", DOMAIN,
                "[{\"kind\":\"application\",\"id\":\"schedules\"}]");
        jdbc.update("INSERT INTO json_rule(id, content) VALUES (?, ?)", DOMAIN, """
                {"classDef":[{"className":"Employee","attrs":[
                  {"name":"id","type":"varchar","enable":true,"primaryKey":true},
                  {"name":"name","type":"varchar","enable":true,"primaryKey":false}
                ]}]}
                """);
        String filesJson = "[{\"path\":\"main.py\",\"content\":" + com.alibaba.fastjson2.JSON.toJSONString(PYTHON_CODE) + "}]";
        jdbc.update("""
                INSERT INTO "function"(id, name, origin, description, operation, parameters, return_def, files, domain_id, created_by, published, create_timestamp, modify_timestamp)
                VALUES ('fn-read', 'Read Employee', 'USER', 'Read', ?, '[{"name":"dept","type":"TYPE_STRING","required":false}]', '{"isVoid":false}', ?, ?, ?, true, 1000, 1000)
                """, Function.OPERATION_READ, filesJson, DOMAIN, ADMIN);
        jdbc.update("""
                INSERT INTO "function"(id, name, origin, description, operation, parameters, return_def, files, domain_id, created_by, published, create_timestamp, modify_timestamp)
                VALUES ('fn-write', 'Write Employee', 'USER', 'Write', ?, '[{"name":"empId","type":"TYPE_STRING","required":true}]', '{"isVoid":true}', ?, ?, ?, true, 1000, 1000)
                """, Function.OPERATION_WRITE, filesJson, DOMAIN, ADMIN);
        jdbc.update("""
                INSERT INTO action(id, name, description, origin, function_id, status, target, domain_id, created_by, approval_mode, adopted, create_timestamp, modify_timestamp, brief, brief_vector)
                VALUES ('act-1', 'Update Employee', 'Desc', 'USER', 'fn-write', ?, '{"className":"Employee","keyParameter":"empId"}', ?, ?, 'auto', true, 1000, 1000, 'brief', '[1,2]'::vector)
                """, Action.STATUS_PUBLISHED, DOMAIN, ADMIN);
        jdbc.update("""
                INSERT INTO metric_view(id, name, origin, type, function_id, description, status, match_questions, domain_id, created_by, adopted, previously_published, create_timestamp, modify_timestamp, brief, brief_vector)
                VALUES ('metric-1', 'Employee Count', 'USER', 'GENERAL', 'fn-read', 'Count', ?, '["how many"]', ?, ?, true, true, 1000, 1000, 'brief', '[1,2]'::vector)
                """, MetricView.STATUS_PUBLISHED, DOMAIN, ADMIN);
        jdbc.update("""
                INSERT INTO metric_view_binding(id, metric_view_id, name, description, parameters, match_questions, brief, brief_vector)
                VALUES ('binding-1', 'metric-1', 'Engineering', 'Eng dept', '{"dept":"eng"}'::jsonb, '["eng count"]', 'eng', '[1,2]'::vector)
                """);
        jdbc.update("""
                INSERT INTO knowledgeindex(knowledge_id, domain_id, knowledge_title, knowledge_text, knowledge_tags, creator_type, status, modify_time, knowledge_vector)
                VALUES ('k-1', ?, 'Guide', 'Text', '["hr"]', 0, 1, '2026-11-30 12:00:00', '[1,2]'::vector)
                """, DOMAIN);

        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES ('alice-id', 'alice', 'Alice', 1, 1)");
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('alice-member', 'alice-id', ?, 0)", DOMAIN);
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES ('mgmt-policy', ?, '0', 'Mgmt', ?, 0)", DOMAIN, PolicyTypes.MANAGEMENT);
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES ('data-policy', ?, '0', 'Data', ?, 0)", DOMAIN, PolicyTypes.BUSINESS_DATA);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('analyst-role', ?, 'Analyst', 0)", DOMAIN);
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES ('rp-1', 'analyst-role', ?, ?)", POLICY, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_user_rlt(id, role_id, user_id) VALUES ('ru-1', 'analyst-role', 'alice-id')");
        jdbc.update("INSERT INTO management_policy_operation(domain_id, policy_id, operation_id) VALUES (?, 'mgmt-policy', ?)", DOMAIN, MGMT_OP);
        jdbc.update("INSERT INTO object_policy_grant(domain_id, policy_id, target_kind, target_key, verb, scope) VALUES (?, ?, 'ACTION', 'act-1', 'EXECUTE', '{\"kind\":\"all\"}'::jsonb)", DOMAIN, POLICY);

        jdbc.update("INSERT INTO sys_org_unit(id, domain_id, parent_id, name, code) VALUES ('org-root', ?, '0', 'HQ', 'hq')", DOMAIN);
        jdbc.update("INSERT INTO sys_org_unit(id, domain_id, parent_id, name, code) VALUES ('org-child', ?, 'org-root', 'Eng', 'eng')", DOMAIN);
        jdbc.update("INSERT INTO sys_org_membership(id, domain_id, user_id, org_id, locked) VALUES ('om-1', ?, 'alice-id', 'org-root', 0)", DOMAIN);
        jdbc.update("INSERT INTO sys_org_position(id, domain_id, org_id, name) VALUES ('pos-root', ?, 'org-root', 'Lead')", DOMAIN);
        jdbc.update("INSERT INTO sys_org_position_assignment(id, domain_id, position_id, user_id) VALUES ('pa-1', ?, 'pos-root', 'alice-id')", DOMAIN);
        jdbc.update("INSERT INTO sys_org_role_grant(id, domain_id, grant_type, source_id, role_id) VALUES ('org-rg-1', ?, 'organization', 'org-root', 'analyst-role')", DOMAIN);
        jdbc.update("INSERT INTO sys_org_grant_scope(id, domain_id, grant_type, source_id, scope_type, target_id, user_id) VALUES ('org-gs-1', ?, 'organization', 'org-root', 'self_organization', NULL, NULL)", DOMAIN);
        jdbc.update("INSERT INTO sys_user_permission_attr(id, domain_id, user_id, attr_name, attr_value) VALUES ('attr-1', ?, 'alice-id', 'region', 'north')", DOMAIN);
        jdbc.update("INSERT INTO sys_permission_attr_source(id, domain_id, attr_name, class_name, match_field, account_field, value_field, match_mode) VALUES ('src-1', ?, 'employeeName', 'Employee', 'id', 'loginCode', 'name', 'ignoreCase')", DOMAIN);
        jdbc.update("INSERT INTO sys_data_permission(id, post_id, class_name, data_type, permission) VALUES ('dp-1', 'data-policy', '/Employee', 2, '{\"name\":1}')");
    }

    @Test
    void aFormatThreeBackupIsRejectedWithoutChangingAttributes() throws Exception {
        seedFullDomainFixture();
        ObjectNode fiveZero = backup();
        fiveZero.put("formatVersion", 3);
        tables(fiveZero).remove("sys_permission_attr_source");

        assertThrows(Refusal.class, () -> preflight(fiveZero));
        assertThrows(Refusal.class, () -> replace(fiveZero));
        assertEquals(1L, count("sys_permission_attr_source"));
        assertEquals(1L, count("sys_user_permission_attr"));
    }

    @Test
    void concurrentDirectorySyncAndDomainConfigReplaceSerializeWithoutDeadlock() throws Exception {
        seedFullDomainFixture();
        ObjectNode bundle = backup();
        JsonNode expectedTables = bundle.get("tables");
        CountDownLatch syncLocked = new CountDownLatch(1);
        CountDownLatch releaseSync = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> syncTx = threads.submit(() -> transactions.executeWithoutResult(status -> {
                organizations.lockDomainForDirectorySync(DOMAIN);
                syncLocked.countDown();
                try {
                    assertTrue(releaseSync.await(10, TimeUnit.SECONDS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new AssertionError(e);
                }
                organizations.deleteOrgUnit("org-child", DOMAIN);
            }));
            assertTrue(syncLocked.await(10, TimeUnit.SECONDS));

            Future<?> replaceTx = threads.submit(() ->
                    imports.replace(new ImportRequest(DOMAIN, bundle, expectedTables), actor, Locale.ENGLISH));
            assertThrows(TimeoutException.class, () -> replaceTx.get(400, TimeUnit.MILLISECONDS));

            releaseSync.countDown();
            syncTx.get(10, TimeUnit.SECONDS);
            ExecutionException replaceError = assertThrows(ExecutionException.class, () -> replaceTx.get(10, TimeUnit.SECONDS));
            ResponseStatusException conflict = assertInstanceOf(ResponseStatusException.class, replaceError.getCause());
            assertEquals(HttpStatus.CONFLICT, conflict.getStatusCode());
            assertEquals("TARGET_CHANGED", conflict.getReason());
        } finally {
            releaseSync.countDown();
            threads.shutdownNow();
        }
        assertEquals(1L, count("sys_org_unit"));
    }

    @Test
    void batchGlobalAccountDeletionAcquiresPostgresMemberLocksInUserIdOrderWithoutDeadlock() throws Exception {
        // Insert u2 before u1 so physical heap order is reverse of user_id order; PostgreSQL LockRows above Sort
        // must lock u1 before u2 in both transactions.
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES ('u2', 'u2', 'U2', 1, 1)");
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES ('u1', 'u1', 'U1', 1, 1)");
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('m-u2', 'u2', ?, 0)", DOMAIN);
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('m-u1', 'u1', ?, 0)", DOMAIN);

        CountDownLatch lockedU1 = new CountDownLatch(1);
        CountDownLatch proceedToU2 = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> syncLike = threads.submit(() -> transactions.executeWithoutResult(status -> {
                DomainMembershipSvc.lockMembers(jdbc, Set.of("u1"), DOMAIN);
                lockedU1.countDown();
                try {
                    assertTrue(proceedToU2.await(10, TimeUnit.SECONDS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new AssertionError(e);
                }
                DomainMembershipSvc.lockMembers(jdbc, Set.of("u2"), DOMAIN);
            }));
            assertTrue(lockedU1.await(10, TimeUnit.SECONDS));

            Set<String> reverseIds = new LinkedHashSet<>(List.of("u2", "u1"));
            Future<?> batchDelete = threads.submit(() -> users.deleteGlobalAccounts(reverseIds));
            assertThrows(TimeoutException.class, () -> batchDelete.get(400, TimeUnit.MILLISECONDS));

            proceedToU2.countDown();
            syncLike.get(10, TimeUnit.SECONDS);
            batchDelete.get(10, TimeUnit.SECONDS);
        } finally {
            proceedToU2.countDown();
            threads.shutdownNow();
        }
        assertEquals(0L, jdbc.queryForObject(
                "SELECT count(*) FROM sys_domain_membership WHERE domain_id = ? AND user_id IN ('u1', 'u2')",
                Long.class, DOMAIN));
    }

    @Test
    void domainConfigExportAndImportNeverCopiesOrDropsEpistemeStorageMetadata() throws Exception {
        String sourceDomain = "source-episteme-domain";
        String sourceAdmin = "source-episteme-admin";
        jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", sourceDomain);
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES (?, ?, ?, 1, 1)",
                sourceAdmin, sourceAdmin, sourceAdmin);
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES ('src-episteme-member', ?, ?, 1)",
                sourceAdmin, sourceDomain);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('src-episteme-admin-role', ?, 'Admin', 1)",
                sourceDomain);
        jdbc.update("INSERT INTO sys_role_user_rlt(id, user_id, role_id) VALUES ('src-episteme-admin-link', ?, 'src-episteme-admin-role')",
                sourceAdmin);
        jdbc.update("INSERT INTO sys_role(id, domain_id, role_name, role_type) VALUES ('src-episteme-member-role', ?, ?, ?)",
                sourceDomain, DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES ('src-episteme-member-policy', ?, '0', 'Member policy', ?, 0)",
                sourceDomain, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES ('src-episteme-member-link', 'src-episteme-member-role', 'src-episteme-member-policy', ?)",
                PolicyTypes.OBJECT);
        insertMemberManagementPolicy(sourceDomain, "src-episteme-member-role", "src-episteme-member-management");
        jdbc.update("""
                INSERT INTO business_config(id, content) VALUES (?, ?)
                """, sourceDomain, """
                {"dataAdapter":"postgresql","embeddingModelProperties":{"baseUrl":"http://embed","modelName":"bge","dimensions":1024},
                 "episteme":{"schema":"episteme_source_only","managedClasses":["source_fact"]}}
                """);
        jdbc.update("""
                INSERT INTO business_config(id, content) VALUES (?, ?)
                """, DOMAIN, """
                {"dataAdapter":"postgresql","embeddingModelProperties":{"baseUrl":"http://embed","modelName":"bge","dimensions":1024},
                 "episteme":{"schema":"episteme_target_own","managedClasses":["target_fact"]}}
                """);
        jdbc.update("INSERT INTO json_rule(id, content) VALUES (?, ?)", sourceDomain,
                "{\"classDef\":[{\"className\":\"Order\",\"attrs\":[{\"name\":\"id\",\"type\":\"varchar\",\"enable\":true,\"primaryKey\":true}]}],\"classlist\":[\"Order\"],\"relationship_rule\":{}}");
        jdbc.update("INSERT INTO json_rule(id, content) VALUES (?, ?)", DOMAIN,
                "{\"classDef\":[{\"className\":\"Legacy\",\"attrs\":[{\"name\":\"id\",\"type\":\"varchar\",\"enable\":true,\"primaryKey\":true}]}],\"classlist\":[\"Legacy\"],\"relationship_rule\":{}}");

        // Neither release nor backup snapshots ever carry business_config or source domain's episteme schema.
        JsonNode sourceRelease = imports.snapshot(sourceDomain, "release", Locale.ENGLISH);
        JsonNode sourceBackup = imports.snapshot(sourceDomain, "backup", Locale.ENGLISH);
        assertFalse(sourceRelease.toString().contains("episteme_source_only"), sourceRelease.toString());
        assertFalse(sourceRelease.toString().contains("\"episteme\""), sourceRelease.toString());
        assertFalse(sourceBackup.toString().contains("episteme_source_only"), sourceBackup.toString());
        assertFalse(sourceBackup.toString().contains("\"episteme\""), sourceBackup.toString());

        // Publishing source domain's release bundle into target preserves target's own episteme block untouched.
        String targetConfigBefore = jdbc.queryForObject(
                "SELECT content FROM business_config WHERE id = ?", String.class, DOMAIN);
        imports.replace(new ImportRequest(DOMAIN, sourceRelease, backup().get("tables")),
                actor, Locale.ENGLISH);
        String targetConfigAfter = jdbc.queryForObject(
                "SELECT content FROM business_config WHERE id = ?", String.class, DOMAIN);
        assertEquals(targetConfigBefore, targetConfigAfter);
        assertTrue(targetConfigAfter.contains("episteme_target_own"));
        assertFalse(targetConfigAfter.contains("episteme_source_only"));

        // Publishing into a target domain without Episteme does not inject source's episteme block either.
        jdbc.update("UPDATE business_config SET content = ? WHERE id = ?",
                "{\"dataAdapter\":\"postgresql\",\"embeddingModelProperties\":{\"baseUrl\":\"http://embed\",\"modelName\":\"bge\",\"dimensions\":1024}}",
                DOMAIN);
        imports.replace(new ImportRequest(DOMAIN, sourceRelease, backup().get("tables")),
                actor, Locale.ENGLISH);
        String plainTargetAfter = jdbc.queryForObject(
                "SELECT content FROM business_config WHERE id = ?", String.class, DOMAIN);
        assertFalse(plainTargetAfter.contains("episteme"), plainTargetAfter);
    }

    @Test
    void systemOwnedActionsAndFunctionsStayOutOfPackagesAndRoundTripWithRetainedActionGrants() throws Exception {
        seedFullDomainFixture();
        // Legacy FunctionDao.save() stored JSONB literal 'null' for user functions without sourceArtifact;
        // verify it is still treated as a user-owned function, not a system-owned one.
        jdbc.update("UPDATE \"function\" SET source_artifact = 'null'::jsonb WHERE id = 'fn-read'");
        String filesJson = "[{\"path\":\"main.py\",\"content\":" + com.alibaba.fastjson2.JSON.toJSONString(PYTHON_CODE) + "}]";
        String sysFnId = "episteme-fn-register";
        String sysActId = "episteme-act-register";
        jdbc.update("""
                INSERT INTO "function"(id, name, origin, description, operation, parameters, return_def, files,
                    source_artifact, domain_id, created_by, published, create_timestamp, modify_timestamp)
                VALUES (?, 'Episteme Register', 'SYSTEM', 'System fn', ?, '[{"name":"document_id","type":"TYPE_STRING"}]',
                    '{"isVoid":true}', ?, '{"kind":"episteme-native","version":1,"operation":"register"}'::jsonb, ?, ?, true, 1000, 1000)
                """, sysFnId, Function.OPERATION_WRITE, filesJson, DOMAIN, ADMIN);
        jdbc.update("""
                INSERT INTO action(id, name, description, origin, function_id, status, domain_id, created_by,
                    approval_mode, adopted, create_timestamp, modify_timestamp)
                VALUES (?, 'Episteme Register', 'System action', 'SYSTEM', ?, ?, ?, ?, 'auto', true, 1000, 1000)
                """, sysActId, sysFnId, Action.STATUS_PUBLISHED, DOMAIN, ADMIN);
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES ('episteme-ops', ?, '0', 'Episteme operators', ?, 0)",
                DOMAIN, PolicyTypes.OBJECT);
        insertGrant(DOMAIN, "episteme-ops", "ACTION", sysActId, "EXECUTE", "{\"kind\":\"all\"}");
        insertGrant(DOMAIN, POLICY, "ACTION", sysActId, "EXECUTE", "{\"kind\":\"all\"}");

        // 1. Backup snapshot excludes system-owned Action & Function and marks grants pointing to them as retained_asset_target.
        var backupBundle = backup();
        assertEquals(1, backupBundle.path("excluded").path("system_action").intValue());
        assertEquals(1, backupBundle.path("excluded").path("system_function").intValue());
        for (JsonNode fn : tables(backupBundle).withArray("function")) {
            assertNotEquals(sysFnId, fn.path("id").asText());
        }
        for (JsonNode act : tables(backupBundle).withArray("action")) {
            assertNotEquals(sysActId, act.path("id").asText());
        }
        int retainedSysActionGrants = 0;
        for (JsonNode grant : tables(backupBundle).withArray("object_policy_grant")) {
            if ("ACTION".equals(grant.path("target_kind").asText()) && sysActId.equals(grant.path("target_key").asText())) {
                assertTrue(grant.path("retained_asset_target").booleanValue());
                retainedSysActionGrants++;
            }
        }
        assertEquals(2, retainedSysActionGrants);

        // 2. Same-domain backup preflight and replace both succeed, keeping system Action/Function intact and restoring grants.
        var step = new EpistemeStartupReconciler.ReconcileStep(null, ADMIN, null);
        when(episteme.reconcileSchemaAndActionsIfInstalled(DOMAIN)).thenReturn(step);
        var beforeTables = backup().path("tables");
        preflight(backupBundle);
        assertEquals(beforeTables, backup().path("tables"));
        verify(episteme, never()).reconcileSchemaAndActionsIfInstalled(anyString());

        ImportResult restored = replace(backupBundle);
        assertTrue(restored.authorizationChanges().skippedGrants().isEmpty());
        verify(episteme).acquireReconciliationLock();
        verify(episteme).reconcileSchemaAndActionsIfInstalled(DOMAIN);
        verify(episteme).reconcileGovernanceAndWorkflowInTransaction(DOMAIN, step);
        assertEquals(1L, jdbc.queryForObject(
                "SELECT count(*) FROM \"function\" WHERE id = ? AND origin = 'SYSTEM' AND source_artifact IS NOT NULL",
                Long.class, sysFnId));
        assertEquals(1L, jdbc.queryForObject(
                "SELECT count(*) FROM action WHERE id = ? AND origin = 'SYSTEM'",
                Long.class, sysActId));
        assertEquals(2L, jdbc.queryForObject(
                "SELECT count(*) FROM object_policy_grant WHERE domain_id = ? AND target_kind = 'ACTION' AND target_key = ?",
                Long.class, DOMAIN, sysActId));

        // 3. Release snapshot also excludes system-owned Action/Function and filters grants pointing to them as retained_asset.
        var releaseBundle = (ObjectNode) imports.snapshot(DOMAIN, "release", Locale.ENGLISH);
        assertEquals(1, releaseBundle.path("excluded").path("system_action").intValue());
        assertEquals(1, releaseBundle.path("excluded").path("system_function").intValue());
        assertEquals(2, releaseBundle.path("excluded").path("object_policy_grant").intValue());
        assertEquals("retained_asset", releaseBundle.path("excluded").path("object_policy_grant_details").get(0).path("reasonCode").asText());
        assertEquals(2, releaseBundle.path("excluded").path("object_policy_grant_details").get(0).path("kinds").path("ACTION").intValue());
        for (JsonNode grant : tables(releaseBundle).withArray("object_policy_grant")) {
            assertNotEquals(sysActId, grant.path("target_key").asText());
        }

        // 4. Legacy or tampered packages containing system-owned Function (with source_artifact or origin=SYSTEM) or Action are rejected.
        assertParityRefusal("system function with source_artifact", "function row ", "system-owned functions", bundle -> {
            tables(bundle).withArray("function").addObject()
                    .put("id", "legacy-sys-fn")
                    .put("name", "Legacy System Function")
                    .put("origin", "SYSTEM")
                    .put("operation", Function.OPERATION_WRITE)
                    .put("files", filesJson)
                    .put("parameters", "[]")
                    .put("domain_id", DOMAIN)
                    .put("published", true)
                    .set("source_artifact", json.createObjectNode().put("kind", "episteme-native").put("version", 1).put("operation", "register"));
        });
        assertParityRefusal("system function without source_artifact", "function row ", "system-owned functions", bundle -> {
            tables(bundle).withArray("function").addObject()
                    .put("id", "legacy-sys-fn-no-artifact")
                    .put("name", "Legacy System Function")
                    .put("origin", "SYSTEM")
                    .put("operation", Function.OPERATION_WRITE)
                    .put("files", filesJson)
                    .put("parameters", "[]")
                    .put("domain_id", DOMAIN)
                    .put("published", true);
        });
        assertParityRefusal("system action", "action row ", "ACTION_SYSTEM_OWNED", bundle -> {
            tables(bundle).withArray("action").addObject()
                    .put("id", "legacy-sys-act")
                    .put("name", "Legacy System Action")
                    .put("origin", "SYSTEM")
                    .put("function_id", "fn-write")
                    .put("status", Action.STATUS_PUBLISHED)
                    .put("domain_id", DOMAIN)
                    .put("approval_mode", "auto")
                    .put("adopted", true);
        });
    }

    private ObjectNode makeReleaseBundleFrom(ObjectNode backupBundle, String sourceDomain) {
        var release = backupBundle.deepCopy();
        release.put("kind", "release");
        ((ObjectNode) release.path("domain")).put("id", sourceDomain);
        var tbls = tables(release);
        tbls.fields().forEachRemaining(entry -> {
            String key = entry.getKey();
            for (var node : entry.getValue()) {
                ObjectNode row = (ObjectNode) node;
                if ("json_rule".equals(key)) row.put("id", sourceDomain);
                else if (row.has("domain_id")) row.put("domain_id", sourceDomain);
                if ("object_policy_grant".equals(key)) row.remove("retained_asset_target");
            }
        });
        return release;
    }

    private ObjectNode backup() throws Exception {
        return (ObjectNode) imports.snapshot(DOMAIN, "backup");
    }

    private void preflight(ObjectNode bundle) throws Exception {
        var request = new ImportRequest(DOMAIN, bundle, backup().get("tables"));
        imports.preflight(request, actor, Locale.ENGLISH);
    }

    private void insertMemberManagementPolicy(String domainId, String roleId, String policyId) {
        jdbc.update("INSERT INTO sys_post(id, domain_id, parent_id, post_name, post_type, full_data) VALUES (?, ?, '0', ?, ?, 0)",
                policyId, domainId, DomainMemberPolicy.MANAGEMENT_POLICY_NAME, PolicyTypes.MANAGEMENT);
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES (?, ?, ?, ?)",
                policyId + "-link", roleId, policyId, PolicyTypes.MANAGEMENT);
    }

    private ImportResult replace(ObjectNode bundle) throws Exception {
        var request = new ImportRequest(DOMAIN, bundle, backup().get("tables"));
        return imports.replace(request, actor, Locale.ENGLISH);
    }

    private static ObjectNode tables(ObjectNode bundle) {
        return (ObjectNode) bundle.path("tables");
    }

    private int indexOfPolicy(ObjectNode bundle, String id) {
        var posts = tables(bundle).withArray("sys_post");
        for (int index = 0; index < posts.size(); index++)
            if (id.equals(posts.get(index).path("id").textValue())) return index;
        throw new AssertionError(id);
    }

    private ObjectNode addKnowledge(ObjectNode bundle, String id, int status) {
        return tables(bundle).withArray("knowledgeindex").addObject().put("knowledge_id", id)
                .put("domain_id", DOMAIN).put("knowledge_title", "Title").put("knowledge_text", "Text")
                .put("creator_type", 0).put("status", status).put("modify_time", "2026-11-30T12:00:00.123456")
                .put("knowledge_vector", "[1,2]");
    }

    private Long count(String table) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table, Long.class);
    }
}
