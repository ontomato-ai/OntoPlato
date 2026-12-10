package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.BusinessConfigDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.dao.VectorRebuildStateDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dao.VectorResourceNaming;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.service.ActionTrialStore;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.PraxisDomainProvisioner;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.identity.PraxisCallerRegistrations;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.SandboxPermissionService;
import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.EntryDependencyChanges;
import io.ontomato.dataengine.service.sys.impl.DomainDataTable;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import io.ontomato.dataengine.upgrade.WorkflowStepGrantUpgrade;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicLong;
import java.util.stream.Collectors;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Real PostgreSQL verification of single-source domain cascade deletion, platform event emission,
 * schema classification completeness, and durable post-commit cleanup recovery.
 */
class DomainDeletionPostgresTest {
    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;
    private PlatformEvents platformEvents;
    private DomainDeletionCleanupRecovery recovery;
    private PraxisCallerRegistrations praxisCallers;

    @BeforeEach
    void open() throws Exception {
        jdbc = database.open();
        String schema = jdbc.queryForObject("SELECT current_schema()", String.class);
        var properties = new Properties();
        properties.setProperty("currentSchema", schema + ",public");
        database.dataSource().setConnectionProperties(properties);
        jdbc.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public");
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));

        // Initialize all entity tables, core DAOs, upgrades, and domain-scoped feature stores.
        for (Class<? extends Entity> entity : List.of(
                SysDomain.class, SysUser.class, SysDomainMembership.class, SysSaTokenKV.class,
                SysRole.class, SysPost.class, SysRolePostRlt.class, SysRoleUserRlt.class,
                SysOrgUnit.class, SysOrgMembership.class, SysOrgPosition.class, SysOrgPositionAssignment.class,
                SysOrgRoleGrant.class, SysOrgGrantScope.class, SysUserPermissionAttr.class, SysDataPermission.class,
                SysApiKey.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        }
        var postDao = new SysPostDaoJdbcImpl(jdbc);
        var rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        var postSvc = new io.ontomato.dataengine.service.sys.impl.PostSvcImpl(
                postDao, null, rolePostDao, new io.ontomato.dataengine.service.authorization.DomainMemberPolicy(jdbc));
        new AuthorizationSchemaUpgrade(jdbc, new SysRoleDaoJdbcImpl(jdbc), postSvc, rolePostDao).run();
        new io.ontomato.dataengine.applications.ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
        new WorkflowStepGrantUpgrade(jdbc).run();
        platformEvents = new PlatformEvents(jdbc);
        platformEvents.initialize();
        recovery = new DomainDeletionCleanupRecovery(jdbc, null, null);
        recovery.initialize();
        praxisCallers = new PraxisCallerRegistrations(jdbc, mock(UserCredentials.class));
        ReflectionTestUtils.invokeMethod(praxisCallers, "initialize");

        var businessConfigDao = new BusinessConfigDao();
        ReflectionTestUtils.setField(businessConfigDao, "jdbcTemplate", jdbc);
        businessConfigDao.initIndex();

        var jsonRuleDao = new JSONRuleDao();
        ReflectionTestUtils.setField(jsonRuleDao, "jdbcTemplate", jdbc);
        jsonRuleDao.initIndex();

        var functionDao = FunctionDao.fromJdbc(jdbc);
        functionDao.initIndex();

        var actionDao = new ActionDao();
        ReflectionTestUtils.setField(actionDao, "jdbcTemplate", jdbc);

        actionDao.initIndex();

        var metricSchemaClass = Class.forName("io.ontomato.dataengine.dao.MetricViewSchema");
        var metricSchemaCtor = metricSchemaClass.getDeclaredConstructor(JdbcTemplate.class);
        metricSchemaCtor.setAccessible(true);
        var metricSchema = metricSchemaCtor.newInstance(jdbc);
        var initMetricSchema = metricSchemaClass.getDeclaredMethod("initialize");
        initMetricSchema.setAccessible(true);
        initMetricSchema.invoke(metricSchema);

        var knowledgeDao = new KnowledgeDao();
        ReflectionTestUtils.setField(knowledgeDao, "jdbcTemplate", jdbc);
        knowledgeDao.initIndex();

        var auditLogDao = new AuditLogDao();
        ReflectionTestUtils.setField(auditLogDao, "jdbcTemplate", jdbc);
        auditLogDao.initIndex();

        var vectorStateDao = new VectorRebuildStateDao();
        ReflectionTestUtils.setField(vectorStateDao, "jdbcTemplate", jdbc);
        vectorStateDao.initIndex();

        var workflowDao = new WorkflowDao();
        ReflectionTestUtils.setField(workflowDao, "jdbcTemplate", jdbc);
        workflowDao.initIndex();

        jdbc.execute(new ClassPathResource("triggers.sql").getContentAsString(StandardCharsets.UTF_8));
        new ActionTrialStore(jdbc, null, null).initialize();
        var sandboxPerms = new SandboxPermissionService(jdbc, null, null, null);
        ReflectionTestUtils.invokeMethod(sandboxPerms, "initialize");
        new QueryGrantService(jdbc, "test-key", null).initialize();
        var agentStore = new OntologyAgentStore(jdbc, new DataSourceTransactionManager(database.dataSource()));
        agentStore.initialize();
        new OntologyAgentModelSettings(jdbc, null).initialize();
        new EntryDependencyChanges(null, null, transactions, jdbc).run();

        // Action drafts, data_sandboxes, query_jobs, reexplain_jobs, governance & action creation tables
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS action_drafts (id uuid PRIMARY KEY, domain_id text NOT NULL);
                CREATE TABLE IF NOT EXISTS data_sandboxes (id text PRIMARY KEY, domain_id text NOT NULL);
                CREATE TABLE IF NOT EXISTS ontology_query_jobs (id uuid NOT NULL, domain_id text NOT NULL, user_id text NOT NULL, kind text NOT NULL, fingerprint text NOT NULL, state jsonb NOT NULL, owner_node text NOT NULL, PRIMARY KEY(domain_id,user_id,id));
                CREATE TABLE IF NOT EXISTS function_reexplain_jobs (job_id uuid PRIMARY KEY, domain_id text NOT NULL, user_id text NOT NULL, owner_node text NOT NULL, state jsonb NOT NULL);
                CREATE TABLE IF NOT EXISTS ontology_action_creation_sessions (id uuid PRIMARY KEY REFERENCES ontology_agent_sessions(id), latest_run_id uuid, revision bigint NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ontology_governance_records (id uuid PRIMARY KEY, owner_id text NOT NULL, domain_id text NOT NULL, latest_run_id uuid, revision bigint NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ontology_governance_windows (run_id uuid PRIMARY KEY, record_id uuid NOT NULL REFERENCES ontology_governance_records(id), external boolean NOT NULL, runtime_host_id text, session_id uuid, expires_at timestamptz NOT NULL, closed boolean NOT NULL DEFAULT false, input_message text);
                CREATE TABLE IF NOT EXISTS ontology_governance_work (run_id uuid PRIMARY KEY, work jsonb NOT NULL, revision bigint NOT NULL DEFAULT 0);
                """);
    }

    private static io.ontomato.dataengine.core.bean.User registrationMember(String domain, String id) {
        var member = mock(io.ontomato.dataengine.core.bean.User.class);
        when(member.getDomainId()).thenReturn(domain);
        when(member.getId()).thenReturn(id);
        return member;
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void sealAndDeleteClearsAllDomainTablesAndDynamicVectorsWhilePreservingOtherDomainsAndGlobals() {
        // Real PG schema guard: every created table in this test schema is classified.
        Set<String> classified = DomainDataTable.DOMAIN_DELETE_ORDER.stream()
                .map(DomainDataTable::key)
                .collect(Collectors.toSet());
        classified.addAll(DomainDataTable.NON_DOMAIN_TABLES);
        List<String> actualTables = jdbc.queryForList(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'",
                String.class);
        List<String> unclassified = actualTables.stream()
                .filter(name -> !name.startsWith("vector-") && !classified.contains(name))
                .sorted()
                .toList();
        assertEquals(List.of(), unclassified, "Unclassified tables found in live PostgreSQL schema");

        String victim = "dom_victim_1202";
        String survivor = "dom_survivor_1202";
        jdbc.update("INSERT INTO sys_user(id, login_code, user_name, active, enable) VALUES ('u1', 'u1', 'User 1', 1, 1)");
        jdbc.update("INSERT INTO sys_application(id, names, entry_path, sort, groups, kind, updated_at) VALUES ('builtin-home', '{}'::jsonb, '/home', 1, '[]'::jsonb, 'native', now())");

        seedDomain(victim);
        seedDomain(survivor);
        var coordinate = new PraxisCallerRegistrations.Coordinate(UUID.randomUUID(), null, null);
        var first = registrationMember(victim, "u1");
        praxisCallers.register(first, coordinate);
        assertThrows(AgentHttpException.class, () -> praxisCallers.register(registrationMember(victim, "u2"), coordinate));
        assertEquals("u1", praxisCallers.requireOwner(victim, coordinate));
        praxisCallers.register(registrationMember(survivor, "u2"), coordinate);
        String victimLongTable = VectorResourceNaming.physicalTable("/VeryLongEnterpriseClassNameExceedingSixtyThreeBytesLimit", "attachments", victim);
        String survivorLongTable = VectorResourceNaming.physicalTable("/VeryLongEnterpriseClassNameExceedingSixtyThreeBytesLimit", "attachments", survivor);
        String victimHShortTable = VectorResourceNaming.physicalTable("h_case", "docs", victim);
        String survivorHShortTable = VectorResourceNaming.physicalTable("h_case", "docs", survivor);
        jdbc.execute("CREATE TABLE \"vector-cls-attr-" + victim + "\" (id text PRIMARY KEY)");
        jdbc.execute("CREATE TABLE \"vector-cls-attr-" + survivor + "\" (id text PRIMARY KEY)");
        jdbc.execute("CREATE TABLE \"" + victimLongTable + "\" (id text PRIMARY KEY)");
        jdbc.execute("CREATE TABLE \"" + survivorLongTable + "\" (id text PRIMARY KEY)");
        jdbc.execute("CREATE TABLE \"" + victimHShortTable + "\" (id text PRIMARY KEY)");
        jdbc.execute("CREATE TABLE \"" + survivorHShortTable + "\" (id text PRIMARY KEY)");

        var cleaner = new JdbcDomainDataCleaner(jdbc, transactions, platformEvents, recovery, null);

        // Step 1: Seal victim domain.
        SysDomain sealed = cleaner.sealDomain(victim);
        assertNotNull(sealed);
        assertEquals("Name-" + victim, sealed.getName());
        assertEquals(0, count("SELECT count(*) FROM sys_domain_membership WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM sys_api_key WHERE domain_id = ?", victim));
        assertEquals(1, count("SELECT count(*) FROM sys_api_key WHERE domain_id = ?", survivor));
        assertEquals(0, count("SELECT count(*) FROM trigger_def WHERE domain_id = ? AND enabled", victim));
        assertEquals(0, count("SELECT count(*) FROM query_runtime_grants WHERE domain_id = ? AND NOT revoked", victim));
        assertEquals(0, count("SELECT count(*) FROM platform_task_credential WHERE domain_id = ?", victim));
        assertEquals(1, count("SELECT count(*) FROM sys_domain_membership WHERE domain_id = ?", survivor));

        // Step 2: Atomic deletion via single-source DomainDataTable.
        cleaner.deleteDomainAtomically(victim, sealed.getName(), "superAdmin", "superAdmin");

        // Every table in DomainDataTable must have 0 rows for victim.
        assertEquals(0, count("SELECT count(*) FROM sys_domain WHERE id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM json_rule WHERE id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM business_config WHERE id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM metric_view WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM metric_view_binding WHERE metric_view_id = ?", "mv-" + victim));
        assertEquals(0, count("SELECT count(*) FROM action WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM \"function\" WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM knowledgeindex WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM vector_rebuild_state WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM audit_log WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM sys_application WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM trigger_def WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM trigger_run WHERE task_id = ?", "tr-" + victim));
        assertEquals(0, count("SELECT count(*) FROM workflow WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM praxis_caller_registration WHERE domain_id = ?", victim));
        assertEquals("u2", praxisCallers.requireOwner(survivor, coordinate));
        assertEquals(0, count("SELECT count(*) FROM workflow_step_grant WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM ontology_agent_sessions WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM ontology_agent_runs WHERE session_id = ?::uuid", sessionUuid(victim)));
        assertEquals(0, count("SELECT count(*) FROM ontology_action_creation_sessions WHERE id = ?::uuid", sessionUuid(victim)));
        assertEquals(0, count("SELECT count(*) FROM ontology_governance_records WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM ontology_governance_windows WHERE record_id = ?::uuid", sessionUuid(victim)));
        assertEquals(0, count("SELECT count(*) FROM ontology_governance_work WHERE run_id = ?::uuid", runUuid(victim)));
        assertEquals(0, count("SELECT count(*) FROM sys_role WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM sys_post WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM sys_data_permission WHERE post_id = ?", "post-" + victim));
        assertEquals(0, count("SELECT count(*) FROM object_policy_grant WHERE domain_id = ?", victim));
        assertEquals(0, count("SELECT count(*) FROM pending_policy_grant WHERE domain_id = ?", victim));

        // Dynamic vector tables (short, h_-prefixed, and hashed long) dropped for victim, kept for survivor.
        assertEquals(0, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", "vector-cls-attr-" + victim));
        assertEquals(0, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", victimLongTable));
        assertEquals(0, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", victimHShortTable));
        assertEquals(1, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", "vector-cls-attr-" + survivor));
        assertEquals(1, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", survivorLongTable));
        assertEquals(1, count("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", survivorHShortTable));

        // Platform event stream recorded domain.deleted with actor and timestamp; pending cleanup recorded.
        var page = platformEvents.read(0, 10);
        assertEquals(1, page.events().size());
        var deleted = assertInstanceOf(PlatformEvents.DomainDeleted.class, page.events().getFirst());
        assertEquals(PlatformEvents.DOMAIN_DELETED, deleted.type());
        assertEquals(victim, deleted.domainId());
        assertEquals("Name-" + victim, deleted.domainName());
        assertEquals("superAdmin", deleted.actorId());
        assertEquals("superAdmin", deleted.actorLoginCode());
        assertNotNull(deleted.occurredAt());
        assertEquals(1, count("SELECT count(*) FROM sys_domain_cleanup_pending WHERE domain_id = ? AND praxis_pending AND vector_files_pending", victim));

        // Survivor domain, global user, and built-in application are untouched.
        assertEquals(1, count("SELECT count(*) FROM sys_domain WHERE id = ?", survivor));
        assertEquals(1, count("SELECT count(*) FROM metric_view WHERE domain_id = ?", survivor));
        assertEquals(1, count("SELECT count(*) FROM audit_log WHERE domain_id = ?", survivor));
        assertEquals(1, count("SELECT count(*) FROM vector_rebuild_state WHERE domain_id = ?", survivor));
        assertEquals(1, count("SELECT count(*) FROM sys_user WHERE id = 'u1'"));
        assertEquals(1, count("SELECT count(*) FROM sys_application WHERE id = 'builtin-home' AND domain_id IS NULL"));

        // Sealing an already-deleted domain returns null cleanly.
        assertNull(cleaner.sealDomain(victim));
    }

    @Test
    void recoveryRetriesTransientVectorAndPraxisFailuresWithBackoffThenClearsPendingRow() {
        var now = new AtomicLong(1_000_000L);
        Clock clock = new Clock() {
            @Override public java.time.ZoneId getZone() { return ZoneOffset.UTC; }
            @Override public Clock withZone(java.time.ZoneId zone) { return this; }
            @Override public Instant instant() { return Instant.ofEpochMilli(now.get()); }
        };
        var vectors = mock(VectorResourceDao.class);
        var praxis = mock(PraxisDomainProvisioner.class);
        doThrow(new IllegalStateException("disk busy")).doNothing().when(vectors).deleteDomainDirectories("dom-retry");
        when(praxis.deprovision("dom-retry"))
                .thenThrow(new IllegalStateException("praxis 503"))
                .thenReturn(true);

        var loop = new DomainDeletionCleanupRecovery(jdbc, vectors, praxis, clock, 10, 3_000L, 2_000L, 30_000L, 180_000L);
        loop.initialize();
        loop.recordPending("dom-retry");

        // Fast-path failure never throws and leaves both flags pending.
        assertDoesNotThrow(() -> loop.tryCleanFastPath("dom-retry"));
        assertEquals(1, count("SELECT count(*) FROM sys_domain_cleanup_pending WHERE domain_id = 'dom-retry' AND praxis_pending AND vector_files_pending"));

        // Before 2s backoff expires, processPending skips it.
        now.addAndGet(1_000L);
        loop.processPending();
        verify(praxis, times(1)).deprovision("dom-retry");

        // After backoff expires, both succeed and the pending row is deleted.
        now.addAndGet(1_500L);
        loop.processPending();
        verify(vectors, times(2)).deleteDomainDirectories("dom-retry");
        verify(praxis, times(2)).deprovision("dom-retry");
        assertEquals(0, count("SELECT count(*) FROM sys_domain_cleanup_pending WHERE domain_id = 'dom-retry'"));
    }

    private void seedDomain(String d) {
        String sId = sessionUuid(d);
        String rId = runUuid(d);
        String oId = outputUuid(d);
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, ?, '')", d, "Name-" + d);
        jdbc.update("INSERT INTO sys_domain_membership(id, user_id, domain_id, is_admin) VALUES (?, 'u1', ?, 1)", "mem-" + d, d);
        jdbc.update("INSERT INTO sys_api_key(id, user_id, domain_id, name, key_hash) VALUES (?, 'u1', ?, 'k', ?)", "key-" + d, d, "hash-" + d);
        jdbc.update("INSERT INTO sys_role(id, role_name, role_type, domain_id) VALUES (?, 'admin', 1, ?)", "role-" + d, d);
        jdbc.update("INSERT INTO sys_post(id, post_name, post_type, domain_id) VALUES (?, 'p', 1, ?)", "post-" + d, d);
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES (?, ?, ?, 1)", "rp-" + d, "role-" + d, "post-" + d);
        jdbc.update("INSERT INTO sys_role_user_rlt(id, role_id, user_id) VALUES (?, ?, 'u1')", "ru-" + d, "role-" + d);
        jdbc.update("INSERT INTO sys_data_permission(id, post_id, data_type, class_name, permission) VALUES (?, ?, 1, '/c', '{}')", "dp-" + d, "post-" + d);
        jdbc.update("INSERT INTO object_policy_grant(domain_id, policy_id, target_kind, target_key, verb, scope) VALUES (?, ?, 'ACTION', 'a1', 'USE', '{}'::jsonb)", d, "post-" + d);
        jdbc.update("INSERT INTO management_policy_group(domain_id, policy_id, group_id, access) VALUES (?, ?, 'records', 'READ')", d, "post-" + d);
        jdbc.update("INSERT INTO pending_policy_grant(domain_id, policy_id, source, change_item_id, actor_id, entry_key, target_kind, target_key, verb, scope) VALUES (?, ?, 'app', 'c1', 'u1', 'e1', 'ACTION', 'a1', 'USE', '{}'::jsonb)", d, "post-" + d);
        jdbc.update("INSERT INTO json_rule(id, content) VALUES (?, '{}')", d);
        jdbc.update("INSERT INTO business_config(id, content) VALUES (?, '{}')", d);
        jdbc.update("INSERT INTO \"function\"(id, name, domain_id) VALUES (?, 'fn', ?)", "fn-" + d, d);
        jdbc.update("INSERT INTO action(id, name, domain_id) VALUES (?, 'act', ?)", "act-" + d, d);
        jdbc.update("INSERT INTO metric_view(id, name, domain_id) VALUES (?, 'mv', ?)", "mv-" + d, d);
        jdbc.update("INSERT INTO metric_view_binding(id, metric_view_id, name, parameters) VALUES (?, ?, 'b', '{}'::jsonb)", "mvb-" + d, "mv-" + d);
        jdbc.update("INSERT INTO knowledgeindex(knowledge_id, knowledge_title, domain_id) VALUES (?, 'k', ?)", "k-" + d, d);
        jdbc.update("INSERT INTO vector_rebuild_state(domain_id, status, cleared) VALUES (?, 'READY', true)", d);
        jdbc.update("INSERT INTO audit_log(id, domain_id, bussiness, by_ai, user_id, operation) VALUES (?, ?, 'SCHEMA', false, 'u1', 'CREATE')", "al-" + d, d);
        jdbc.update("INSERT INTO sys_application(id, names, entry_path, sort, groups, domain_id, kind, updated_at) VALUES (?, '{}'::jsonb, '/p', 1, '[]'::jsonb, ?, 'product', now())", "app-" + d, d);
        jdbc.update("INSERT INTO entry_dependency_publication_cursor(domain_id, source, sequence) VALUES (?, 'app', 1)", d);
        jdbc.update("INSERT INTO workflow(id, name, domain_id) VALUES (?, 'wf', ?)", "wf-" + d, d);
        jdbc.update("INSERT INTO workflow_version(id, workflow_id, domain_id, version) VALUES (?, ?, ?, 1)", "wfv-" + d, "wf-" + d, d);
        jdbc.update("INSERT INTO workflow_event(id, workflow_id, domain_id, version, event) VALUES (?, ?, ?, 1, 'CREATED')", "wfe-" + d, "wf-" + d, d);
        jdbc.update("INSERT INTO workflow_step_grant(domain_id, workflow_id, active_version, step_no, role_id, action_id, scope) VALUES (?, ?, 1, 1, ?, ?, 'all')", d, "wf-" + d, "role-" + d, "act-" + d);
        jdbc.update("INSERT INTO workflow_legacy_action_gate(domain_id, workflow_id) VALUES (?, ?)", d, "wf-" + d);
        jdbc.update("INSERT INTO trigger_def(id, domain_id, creator_id, executor_id, status, target_kind, target_id, title, content, summary, frequency, time_zone, enabled, next_run_at, locale) VALUES (?, ?, 'u1', 'u1', 'PUBLISHED', 'action', ?, 't', '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 'UTC', true, now(), 'en')", "tr-" + d, d, "act-" + d);
        jdbc.update("INSERT INTO trigger_def(id, domain_id, creator_id, executor_id, status, target_kind, target_id, title, content, summary, frequency, time_zone, enabled, pause_code, pause_message, next_run_at, locale) VALUES (?, ?, 'u1', 'u1', 'PUBLISHED', 'action', ?, 't-paused', '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 'UTC', true, 'AUTH', 'paused', NULL, 'en')", "tr-paused-" + d, d, "act-" + d);
        jdbc.update("INSERT INTO trigger_run(id, task_id, definition_snapshot, trigger) VALUES (?::uuid, ?, '{}'::jsonb, 'schedule')", rId, "tr-" + d);
        jdbc.update("INSERT INTO platform_task_credential(domain_id, creator_id, valid) VALUES (?, 'u1', true)", d);
        jdbc.update("INSERT INTO action_drafts(id, domain_id) VALUES (?::uuid, ?)", rId, d);
        jdbc.update("INSERT INTO action_trials(id, domain_id, digest, status) VALUES (?, ?, 'h', 'PASSED')", "at-" + d, d);
        jdbc.update("INSERT INTO data_sandboxes(id, domain_id) VALUES (?, ?)", "sb-" + d, d);
        jdbc.update("INSERT INTO data_sandbox_probes(domain_id, connection_fingerprint, status, can_create_and_drop, checked_at, details) VALUES (?, 'fp', 'OK', true, now(), '{}'::jsonb)", d);
        jdbc.update("INSERT INTO query_runtime_grants(id, run_id, domain_id, expires_at, revoked) VALUES (?, 'r1', ?, 9999999999999, false)", "qrg-" + d, d);
        jdbc.update("INSERT INTO ontology_query_jobs(id, domain_id, user_id, kind, fingerprint, state, owner_node) VALUES (?::uuid, ?, 'u1', 'output', 'fp', '{}'::jsonb, 'n1')", rId, d);
        jdbc.update("INSERT INTO function_reexplain_jobs(job_id, domain_id, user_id, owner_node, state) VALUES (?::uuid, ?, 'u1', 'n1', '{}'::jsonb)", rId, d);
        jdbc.update("INSERT INTO ontology_agent_settings(domain_id, agent_id, model_selection) VALUES (?, ?::uuid, '{}'::jsonb)", d, sId);
        jdbc.update("INSERT INTO ontology_knowledge_submissions(id, knowledge_id, user_id, domain_id, session_id, run_id, quote) VALUES (?::uuid, ?, 'u1', ?, ?::uuid, ?::uuid, 'q')", rId, "k-" + d, d, sId, rId);
        jdbc.update("INSERT INTO ontology_platform_authoring_runs(run_id, session_id, user_id, domain_id) VALUES (?::uuid, ?::uuid, 'u1', ?)", rId, sId, d);
        jdbc.update("INSERT INTO ontology_agent_sessions(id, user_id, domain_id, agent_id) VALUES (?::uuid, 'u1', ?, ?::uuid)", sId, d, sId);
        jdbc.update("INSERT INTO ontology_retrieval_callers(id, user_id, domain_id, input_hash, input, closed, deadline) VALUES (?::uuid, 'u1', ?, 'h', '{}'::jsonb, false, now())", sId, d);
        jdbc.update("INSERT INTO ontology_agent_runs(id, session_id, input_hash, request, open, deadline, caller_id, external, decision_revision) VALUES (?::uuid, ?::uuid, 'h', '{}'::jsonb, true, now(), ?::uuid, false, 0)", rId, sId, sId);
        jdbc.update("INSERT INTO ontology_action_creation_sessions(id, latest_run_id) VALUES (?::uuid, ?::uuid)", sId, rId);
        jdbc.update("INSERT INTO ontology_retrievals(id, input, current_run_id) VALUES (?::uuid, '{}'::jsonb, ?::uuid)", sId, rId);
        jdbc.update("INSERT INTO ontology_retrieval_outputs(id, run_id, input_hash, request) VALUES (?::uuid, ?::uuid, 'h', '{}'::jsonb)", oId, rId);
        jdbc.update("INSERT INTO ontology_retrieval_artifacts(artifact_id, output_id, run_id, path) VALUES (?::uuid, ?::uuid, ?::uuid, 'a.csv')", oId, oId, rId);
        jdbc.update("INSERT INTO ontology_retrieval_deliveries(run_id, source, source_id, data) VALUES (?::uuid, 'out', ?::uuid, '{}'::jsonb)", rId, oId);
        jdbc.update("INSERT INTO ontology_generations(run_id, business_id, kind, owner_node) VALUES (?::uuid, 'b', 'action', 'n1')", rId);
        jdbc.update("INSERT INTO ontology_generation_tests(run_id, digest, execution_id) VALUES (?::uuid, 'h', ?::uuid)", rId, oId);
        jdbc.update("INSERT INTO ontology_governance_records(id, owner_id, domain_id, latest_run_id) VALUES (?::uuid, 'u1', ?, ?::uuid)", sId, d, rId);
        jdbc.update("INSERT INTO ontology_governance_windows(run_id, record_id, external, expires_at) VALUES (?::uuid, ?::uuid, false, now())", rId, sId);
        jdbc.update("INSERT INTO ontology_governance_work(run_id, work) VALUES (?::uuid, '{}'::jsonb)", rId);
    }

    private int count(String sql, Object... args) {
        Integer value = jdbc.queryForObject(sql, Integer.class, args);
        return value == null ? 0 : value;
    }

    private static String sessionUuid(String domain) {
        return UUID.nameUUIDFromBytes(("session:" + domain).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private static String runUuid(String domain) {
        return UUID.nameUUIDFromBytes(("run:" + domain).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private static String outputUuid(String domain) {
        return UUID.nameUUIDFromBytes(("output:" + domain).getBytes(StandardCharsets.UTF_8)).toString();
    }
}
