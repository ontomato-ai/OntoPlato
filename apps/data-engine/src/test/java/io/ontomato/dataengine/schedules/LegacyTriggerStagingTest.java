package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.parse;
import static org.junit.jupiter.api.Assertions.*;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.core.utils.AuthCryptoTestSupport;
import io.ontomato.dataengine.core.utils.AuthCrypto;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

class LegacyTriggerStagingTest {
    private static final String LEGACY_SECRET = "legacy-model-runtime-token-for-test";
    private static final String TARGET_SECRET = "target-ontology-runtime-token-for-test";
    private static final Clock FIXED_CLOCK = Clock.fixed(Instant.parse("2026-12-01T02:00:00Z"), ZoneOffset.UTC);

    private JdbcTemplate engineDb;
    private TransactionTemplate engineTx;
    private JdbcTemplate workbenchDb;
    private TransactionTemplate workbenchTx;
    private DomainMemberPolicy memberPolicy;
    private JdbcAuthorizationStore authStore;
    private AuthCrypto authCrypto;

    @BeforeEach
    void setUp() {
        authCrypto = AuthCryptoTestSupport.installEphemeral();
        var engineDs = new DriverManagerDataSource(
                "jdbc:h2:mem:engine_" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1",
                "sa", "");
        var workbenchDs = new DriverManagerDataSource(
                "jdbc:h2:mem:wb_" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1",
                "sa", "");
        engineDb = new JdbcTemplate(engineDs);
        engineTx = new TransactionTemplate(new DataSourceTransactionManager(engineDs));
        workbenchDb = new JdbcTemplate(workbenchDs);
        workbenchTx = new TransactionTemplate(new DataSourceTransactionManager(workbenchDs));
        memberPolicy = new DomainMemberPolicy(engineDb);
        authStore = new JdbcAuthorizationStore(engineDb, memberPolicy);

        installEngineSchema();
        installWorkbenchSchema();
    }

    @AfterEach
    void tearDown() {
        AuthCrypto.clearActive();
    }

    private void installEngineSchema() {
        engineDb.execute("""
                CREATE TABLE sys_domain (id text PRIMARY KEY, name text);
                CREATE TABLE sys_user (id text PRIMARY KEY, login_code text, active int, enable int);
                CREATE TABLE sys_domain_membership (
                    id text PRIMARY KEY, user_id text, domain_id text, is_admin int,
                    api_key_hash text, internal_api_key_hash text, create_time timestamp
                );
                CREATE TABLE sys_role (id text PRIMARY KEY, domain_id text, role_name text, role_type int);
                CREATE TABLE sys_role_user_rlt (id text PRIMARY KEY, role_id text, user_id text);
                CREATE TABLE sys_post (id text PRIMARY KEY, domain_id text, post_type int, post_name text);
                CREATE TABLE sys_role_post_rlt (role_id text, post_id text, post_type int);
                CREATE TABLE object_policy_grant (
                    domain_id text, policy_id text, target_kind text, target_key text, verb text, scope jsonb,
                    PRIMARY KEY (domain_id, policy_id, target_kind, target_key, verb, scope)
                );
                CREATE TABLE function (id text PRIMARY KEY, domain_id text, operation text, parameters text);
                CREATE TABLE action (id text PRIMARY KEY, domain_id text, function_id text, status text);
                CREATE TABLE write_task (
                    id varchar(64) PRIMARY KEY, name varchar(255), description text, function_id varchar(64),
                    status varchar(32), cron varchar(64), class_names text, service_id varchar(64),
                    domain_id varchar(64), create_timestamp bigint, modify_timestamp bigint
                );
                CREATE TABLE write_task_result (
                    id varchar(64) PRIMARY KEY, write_task_id varchar(64), execute_timestamp bigint,
                    result text, error text, spend_time bigint
                );
                CREATE TABLE governed_product_object (
                    domain_id text NOT NULL, kind text NOT NULL, id text NOT NULL, owner_id text,
                    name text NOT NULL DEFAULT '', status text NOT NULL DEFAULT 'ACTIVE',
                    revision int NOT NULL DEFAULT 1, definition text NOT NULL,
                    PRIMARY KEY (domain_id, kind, id)
                );
                """);
    }

    private void installWorkbenchSchema() {
        workbenchDb.execute("""
                CREATE TABLE analysis_schedule_rules (
                    id text PRIMARY KEY, agent_id text NOT NULL, user_id text NOT NULL, domain_id text NOT NULL,
                    name text NOT NULL, description text DEFAULT '', question text, schedule_expression text,
                    enabled boolean NOT NULL DEFAULT true, notify_email text, notify_on_complete boolean NOT NULL DEFAULT false,
                    token text, paused_for_credential boolean NOT NULL DEFAULT false, last_error text,
                    last_run_at bigint, next_run_at bigint, created_at bigint NOT NULL, updated_at bigint NOT NULL
                );
                CREATE TABLE analysis_schedule_credentials (
                    domain_id text NOT NULL, user_id text NOT NULL, sealed_key text, state text NOT NULL,
                    updated_at bigint NOT NULL, PRIMARY KEY (domain_id, user_id)
                );
                """);
    }

    private void seedDomain(String domainId, boolean grantTriggerCreate) {
        engineDb.update("INSERT INTO sys_domain VALUES (?, ?)", domainId, domainId);
        String memberRole = "member-role-" + domainId;
        String memberPost = "member-post-" + domainId;
        engineDb.update("INSERT INTO sys_role VALUES (?, ?, ?, ?)",
                memberRole, domainId, DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
        engineDb.update("INSERT INTO sys_post VALUES (?, ?, ?, ?)",
                memberPost, domainId, PolicyTypes.OBJECT, "域成员默认对象策略");
        engineDb.update("INSERT INTO sys_role_post_rlt VALUES (?, ?, ?)",
                memberRole, memberPost, PolicyTypes.OBJECT);
        if (grantTriggerCreate) {
            authStore.grantObject(new ObjectGrant(
                    memberPost, new ObjectTarget(domainId, Kind.TRIGGER, ""), Verb.CREATE, null));
        }
    }

    private void seedMember(String domainId, String userId, boolean active, boolean adminRole,
                            String internalRawKey, String createTime) {
        engineDb.update("MERGE INTO sys_user KEY(id) VALUES (?, ?, ?, ?)",
                userId, userId, active ? 1 : 0, active ? 1 : 0);
        String internalHash = internalRawKey == null ? null : authCrypto.hashApiKey(internalRawKey);
        engineDb.update("INSERT INTO sys_domain_membership VALUES (?, ?, ?, ?, NULL, ?, ?)",
                domainId + ":" + userId, userId, domainId, adminRole ? 1 : 0, internalHash, createTime);
        if (adminRole) {
            String adminRoleId = "admin-role-" + domainId;
            engineDb.update("MERGE INTO sys_role KEY(id) VALUES (?, ?, 'admin', 1)", adminRoleId, domainId);
            engineDb.update("INSERT INTO sys_role_user_rlt VALUES (?, ?, ?)",
                    "ru-" + domainId + "-" + userId, adminRoleId, userId);
        }
    }

    /** Produces the exact v4.1.9 Node schedule-credentials.ts ciphertext format: stc1. + Base64URL(nonce[12]||tag[16]||ct). */
    private static String sealLegacyCredential(String plaintext, String secret) throws Exception {
        byte[] nonce = new byte[12];
        new SecureRandom().nextBytes(nonce);
        byte[] key = MessageDigest.getInstance("SHA-256")
                .digest(("workbench-scheduled-credential-v1\0" + secret).getBytes(StandardCharsets.UTF_8));
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
        byte[] ctAndTag = cipher.doFinal(plaintext.getBytes(StandardCharsets.UTF_8));
        int ctLen = ctAndTag.length - 16;
        byte[] wire = ByteBuffer.allocate(12 + 16 + ctLen)
                .put(nonce)
                .put(ctAndTag, ctLen, 16)
                .put(ctAndTag, 0, ctLen)
                .array();
        return LegacyTriggerStaging.LEGACY_CREDENTIAL_PREFIX
                + Base64.getUrlEncoder().withoutPadding().encodeToString(wire);
    }

    private static String openTargetCredential(String sealed, String secret) throws Exception {
        byte[] bytes = Base64.getDecoder().decode(sealed);
        byte[] key = MessageDigest.getInstance("SHA-256")
                .digest(("platform-task-v1\0" + secret).getBytes(StandardCharsets.UTF_8));
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"),
                new GCMParameterSpec(128, Arrays.copyOf(bytes, 12)));
        return new String(cipher.doFinal(Arrays.copyOfRange(bytes, 12, bytes.length)), StandardCharsets.UTF_8);
    }

    private static JsonNode jsonColumn(Object value) {
        String raw = value instanceof byte[] bytes ? new String(bytes, StandardCharsets.UTF_8) : value.toString();
        JsonNode node = parse(raw);
        // H2 MODE=PostgreSQL wraps CAST(? AS jsonb) VARCHAR params as a JSON string scalar; PostgreSQL parses them directly.
        if (node.isTextual()) {
            return parse(node.asText());
        }
        return node;
    }

    private LegacyTriggerStaging staging(String legacySecret) {
        return new LegacyTriggerStaging(
                engineDb, engineTx, workbenchDb, workbenchTx,
                memberPolicy, authStore, authCrypto, legacySecret, TARGET_SECRET, FIXED_CLOCK);
    }

    @Test
    void blocksWithoutFallbackWriteWhenAnyDomainLacksDefaultTriggerCreate() {
        seedDomain("d1", true);
        seedDomain("d2", false);

        var result = staging(LEGACY_SECRET).stage(
                new LegacyTriggerStaging.StageRequest(Map.of(), "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertTrue(result.blocked());
        assertTrue(result.blockers().stream().anyMatch(msg -> msg.contains("work_item-51829473") && msg.contains("d2")));
        // Must NOT perform any fallback grant write.
        assertTrue(authStore.policyCreateGrants("d2", java.util.Set.of("member-post-d2"), java.util.Set.of(Kind.TRIGGER)).isEmpty());
        // Source tables must remain untouched when blocked.
        assertTrue(LegacyTriggerStaging.tableExists(engineDb, "write_task"));
        assertTrue(LegacyTriggerStaging.tableExists(workbenchDb, "analysis_schedule_rules"));
        assertFalse(LegacyTriggerStaging.tableExists(engineDb, "platform_task"));
    }

    @Test
    void parsesAllValidLegacyScheduleShapesAndRefusesNonEquivalentOnes() {
        assertEquals(parse("{\"kind\":\"interval\",\"every\":30,\"unit\":\"minute\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("30m"));
        assertEquals(parse("{\"kind\":\"interval\",\"every\":2,\"unit\":\"hour\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("  2 H  "));
        assertEquals(parse("{\"kind\":\"interval\",\"every\":3,\"unit\":\"day\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("3d"));
        assertEquals(parse("{\"kind\":\"interval\",\"every\":15,\"unit\":\"minute\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("*/15"));
        assertEquals(parse("{\"kind\":\"daily\",\"time\":\"09:05\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("1d@9:05"));
        assertEquals(parse("{\"kind\":\"weekly\",\"weekday\":7,\"time\":\"08:00\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("7d@08:00/7"));
        assertEquals(parse("{\"kind\":\"monthly\",\"day\":31,\"time\":\"23:59\"}"),
                LegacyTriggerStaging.parseLegacyScheduleExpression("30d@23:59/31"));

        // Non-equivalent or invalid 4.1.9 expressions must return null (never guess).
        for (String bad : List.of("", "  ", "2d@09:00", "0m", "1001h", "*/0", "*/1001",
                "1d@24:00", "1d@09:60", "7d@08:00/0", "7d@08:00/8", "30d@08:00/0", "30d@08:00/32", "every day")) {
            assertNull(LegacyTriggerStaging.parseLegacyScheduleExpression(bad), "Should reject: " + bad);
        }
    }

    @Test
    void stagesRulesCredentialsAndHandlesPausedLegacyEdgeShapesWithoutSecretLeakage() throws Exception {
        seedDomain("d1", true);
        String aliceKey = "ak_alice_valid_internal_key_1234567890";
        String bobKey = "ak_bob_rotated_old_key_12345678901234";
        seedMember("d1", "alice", true, false, aliceKey, "2026-01-01 00:00:00");
        seedMember("d1", "bob", true, false, "ak_bob_current_new_key_1234567890123", "2026-01-02 00:00:00");
        seedMember("d1", "carol", true, false, null, "2026-01-03 00:00:00");
        seedMember("d1", "disabled-user", false, false, null, "2026-01-04 00:00:00");

        String aliceSealed = sealLegacyCredential(aliceKey, LEGACY_SECRET);
        String bobSealed = sealLegacyCredential(bobKey, LEGACY_SECRET);
        workbenchDb.update("INSERT INTO analysis_schedule_credentials VALUES ('d1','alice',?,'valid',1000)", aliceSealed);
        workbenchDb.update("INSERT INTO analysis_schedule_credentials VALUES ('d1','bob',?,'valid',1000)", bobSealed);

        String agentActive = UUID.randomUUID().toString();
        String agentDisabled = UUID.randomUUID().toString();
        engineDb.update(
                "INSERT INTO governed_product_object VALUES ('d1','AGENT',?,NULL,'营收分析师','ACTIVE',1,'{\"enabled\":true}')",
                agentActive);
        engineDb.update(
                "INSERT INTO governed_product_object VALUES ('d1','AGENT',?,NULL,'停用助手','DISABLED',1,'{\"enabled\":false}')",
                agentDisabled);

        String rActive = UUID.randomUUID().toString();
        String rPausedCred = "legacy-non-uuid-rule-1";
        String rDisabledLeftoverEmail = UUID.randomUUID().toString();
        String rBobInvalidCred = UUID.randomUUID().toString();
        String rBadFreq = UUID.randomUUID().toString();
        String rBadEmail = UUID.randomUUID().toString();
        String rDisabledAgent = UUID.randomUUID().toString();
        String rDisabledUser = UUID.randomUUID().toString();
        String rMissingAgent = UUID.randomUUID().toString();

        // 1. Active rule with non-empty description, blank question fallback to name, >200 title truncation tested separately.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','alice','d1','每日营收播报','这是需要保留的说明文字','','1d@9:05',true,'ops@example.com',true,'legacy-jwt-secret',false,NULL,NULL,NULL,1700000000000,1700000001000)
                """, rActive);
        // 2. Non-UUID rule with 4.1.9 paused_for_credential=true & enabled=false -> 5.0 enabled=true, unpaused, ready to auto-reissue when due.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','carol','d1','凭据暂停规则','','检查昨日异常','7d@08:00/7',false,NULL,false,NULL,true,'原凭据失效提示',NULL,NULL,1700000000000,1700000002000)
                """, rPausedCred);
        // 3. Disabled rule with notify_on_complete=false & leftover dirty notify_email -> notify_email must be dropped.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','alice','d1','已关闭规则','','关闭中的分析','  2 H  ',false,'stale-not-an-email',false,NULL,false,NULL,NULL,NULL,1700000000000,1700000003000)
                """, rDisabledLeftoverEmail);
        // 4. Bob's enabled rule whose sealed key fails hash verification -> stays enabled & unpaused; scheduler auto-reissues when due.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','bob','d1','Bob定时','Bob说明','汇总告警','*/15',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000004000)
                """, rBobInvalidCred);
        // 5. Unconvertible frequency 2d@09:00 -> skipped.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','alice','d1','隔日规则','','隔日分析','2d@09:00',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000005000)
                """, rBadFreq);
        // 6. notify_on_complete=true with invalid email -> skipped.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','alice','d1','坏邮箱规则','','分析','30d@23:59/31',true,'not-an-email',true,NULL,false,NULL,NULL,NULL,1700000000000,1700000006000)
                """, rBadEmail);
        // 7. Enabled rule targeting disabled agent -> paused target_unavailable.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-disabled','alice','d1','停用智能体规则','','分析','30m',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000007000)
                """, rDisabledAgent);
        // 8. Enabled rule belonging to inactive user -> paused creator_unavailable.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-1','disabled-user','d1','离职成员规则','','分析','30m',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000008000)
                """, rDisabledUser);
        // 9. Missing/unmigrated agent -> skipped.
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'old-agent-missing','alice','d1','缺失智能体规则','','分析','30m',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000009000)
                """, rMissingAgent);

        var agentMap = Map.of("d1", Map.of(
                "old-agent-1", agentActive,
                "old-agent-disabled", agentDisabled));

        var result = staging(LEGACY_SECRET).stage(
                new LegacyTriggerStaging.StageRequest(agentMap, "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertFalse(result.blocked());
        // Zero credential / token leakage in JSON result!
        String serialized = JSON.toJSONString(result);
        assertFalse(serialized.contains(aliceKey));
        assertFalse(serialized.contains(bobKey));
        assertFalse(serialized.contains(aliceSealed));
        assertFalse(serialized.contains(bobSealed));
        assertFalse(serialized.contains("legacy-jwt-secret"));

        // Alice credential re-sealed validly with target secret; Bob invalidated.
        var aliceCred = engineDb.queryForMap(
                "SELECT sealed_key, valid FROM platform_task_credential WHERE domain_id='d1' AND creator_id='alice'");
        assertEquals(Boolean.TRUE, aliceCred.get("valid"));
        assertEquals(aliceKey, openTargetCredential(aliceCred.get("sealed_key").toString(), TARGET_SECRET));

        var bobCred = engineDb.queryForMap(
                "SELECT sealed_key, valid FROM platform_task_credential WHERE domain_id='d1' AND creator_id='bob'");
        assertEquals(Boolean.FALSE, bobCred.get("valid"));
        assertNull(bobCred.get("sealed_key"));

        // Carol had no legacy credential row; no synthetic invalid row is fabricated because 5.0 auto-reissues when due.
        assertEquals(0, engineDb.queryForObject(
                "SELECT COUNT(*) FROM platform_task_credential WHERE domain_id='d1' AND creator_id='carol'", Integer.class));

        // 6 rules staged, 3 skipped (badFreq, badEmail, missingAgent).
        assertEquals(Map.of("d1", 6L), result.expectedDefinitionsByDomain());
        assertEquals(3, result.rules().stream().filter(r -> "skipped".equals(r.outcome())).count());

        // Check active rule staged cleanly & instruction fell back to name.
        var activeRow = engineDb.queryForMap("SELECT * FROM platform_task WHERE id = ?", UUID.fromString(rActive));
        assertEquals(Boolean.TRUE, activeRow.get("enabled"));
        assertNull(activeRow.get("pause_code"));
        assertNotNull(activeRow.get("next_run_at"));
        assertEquals("ops@example.com", activeRow.get("notify_email"));
        JsonNode activeContent = jsonColumn(activeRow.get("content"));
        assertEquals(agentActive, activeContent.get("agentId").asText());
        assertEquals("每日营收播报", activeContent.get("instruction").asText());

        // Check non-UUID rule deterministic UUID & legacy credential pause cleared for automatic recovery on schedule.
        UUID expectedCarolUuid = LegacyTriggerStaging.deterministicUuid("4.1.9:analysis_schedule_rules:d1:" + rPausedCred);
        var carolRow = engineDb.queryForMap("SELECT * FROM platform_task WHERE id = ?", expectedCarolUuid);
        assertEquals(Boolean.TRUE, carolRow.get("enabled"));
        assertNull(carolRow.get("pause_code"));
        assertNull(carolRow.get("pause_message"));
        assertNotNull(carolRow.get("next_run_at"));

        // Check disabled rule dropped leftover notify_email.
        var disabledRow = engineDb.queryForMap("SELECT * FROM platform_task WHERE id = ?", UUID.fromString(rDisabledLeftoverEmail));
        assertEquals(Boolean.FALSE, disabledRow.get("enabled"));
        assertNull(disabledRow.get("notify_email"));
        assertNull(disabledRow.get("pause_code"));

        // Check Bob recovers on schedule while disabledAgent and disabledUser remain paused.
        var bobRow = engineDb.queryForMap("SELECT enabled, pause_code, next_run_at FROM platform_task WHERE id = ?",
                UUID.fromString(rBobInvalidCred));
        assertEquals(Boolean.TRUE, bobRow.get("enabled"));
        assertNull(bobRow.get("pause_code"));
        assertNotNull(bobRow.get("next_run_at"));
        assertEquals("target_unavailable", engineDb.queryForObject(
                "SELECT pause_code FROM platform_task WHERE id = ?", String.class, UUID.fromString(rDisabledAgent)));
        assertEquals("creator_unavailable", engineDb.queryForObject(
                "SELECT pause_code FROM platform_task WHERE id = ?", String.class, UUID.fromString(rDisabledUser)));

        // Non-empty descriptions collected for post-TriggerUpgrade backfill (rActive + rBobInvalidCred).
        assertEquals(2, result.descriptionUpdates().size());
        assertTrue(result.descriptionUpdates().stream().anyMatch(
                u -> rActive.equals(u.triggerId()) && "这是需要保留的说明文字".equals(u.description())));

        // Workbench predecessor tables retired.
        assertFalse(LegacyTriggerStaging.tableExists(workbenchDb, "analysis_schedule_rules"));
        assertFalse(LegacyTriggerStaging.tableExists(workbenchDb, "analysis_schedule_credentials"));
    }

    @Test
    void stagesConvertibleWriteTasksPausedWithHistoryAndSkipsAmbiguousOrInvalidOnes() {
        seedDomain("d1", true);
        // Earliest active admin (role_type=1) should be selected deterministically.
        seedMember("d1", "admin-later", true, true, null, "2026-02-01 00:00:00");
        seedMember("d1", "admin-first", true, true, null, "2026-01-01 00:00:00");
        seedMember("d1", "admin-inactive", false, true, null, "2025-01-01 00:00:00");

        // Functions & Actions
        engineDb.update("INSERT INTO function VALUES ('fn-ok','d1','OPERATION_WRITE','[]')");
        engineDb.update("INSERT INTO action VALUES ('act-ok','d1','fn-ok','PUBLISHED')");

        engineDb.update("INSERT INTO function VALUES ('fn-no-act','d1','OPERATION_WRITE','[]')");

        engineDb.update("INSERT INTO function VALUES ('fn-multi','d1','OPERATION_WRITE','[]')");
        engineDb.update("INSERT INTO action VALUES ('act-m1','d1','fn-multi','PUBLISHED')");
        engineDb.update("INSERT INTO action VALUES ('act-m2','d1','fn-multi','PUBLISHED')");

        engineDb.update("INSERT INTO function VALUES ('fn-file','d1','OPERATION_WRITE','[{\"name\":\"doc\",\"type\":\"TYPE_FILE\"}]')");
        engineDb.update("INSERT INTO action VALUES ('act-file','d1','fn-file','PUBLISHED')");

        String wtRunning = UUID.randomUUID().toString();
        String wtStopped = "legacy-wt-stopped";
        String wtNoAction = UUID.randomUUID().toString();
        String wtMultiAction = UUID.randomUUID().toString();
        String wtFileAction = UUID.randomUUID().toString();
        String wtWrongService = UUID.randomUUID().toString();
        String wtBadCron = UUID.randomUUID().toString();

        engineDb.update("INSERT INTO write_task VALUES (?,'每日回写','写任务说明','fn-ok','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)", wtRunning);
        engineDb.update("INSERT INTO write_task VALUES (?,'停用写任务','','fn-ok','STOPPED','0 30 3 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)", wtStopped);
        engineDb.update("INSERT INTO write_task VALUES (?,'无动作写任务','','fn-no-act','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)", wtNoAction);
        engineDb.update("INSERT INTO write_task VALUES (?,'多动作写任务','','fn-multi','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)", wtMultiAction);
        engineDb.update("INSERT INTO write_task VALUES (?,'文件动作写任务','','fn-file','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)", wtFileAction);
        engineDb.update("INSERT INTO write_task VALUES (?,'异服务写任务','','fn-ok','RUNNING','0 0 2 * * *',NULL,'svc-other','d1',1700000000000,1700000001000)", wtWrongService);
        engineDb.update("INSERT INTO write_task VALUES (?,'坏Cron写任务','','fn-ok','RUNNING','not a cron',NULL,'svc-1','d1',1700000000000,1700000001000)", wtBadCron);

        String rOk = UUID.randomUUID().toString();
        String rFail = "legacy-run-fail";
        String rSkippedParent = UUID.randomUUID().toString();
        String rTrulyOrphan = UUID.randomUUID().toString();
        engineDb.update("INSERT INTO write_task_result VALUES (?,?,1700000010000,'ok',NULL,250)", rOk, wtRunning);
        engineDb.update("INSERT INTO write_task_result VALUES (?,?,1700000020000,NULL,'boom',100)", rFail, wtStopped);
        engineDb.update("INSERT INTO write_task_result VALUES (?,?,1700000030000,'ignored',NULL,50)", rSkippedParent, wtNoAction);
        engineDb.update("INSERT INTO write_task_result VALUES (?,?,1700000040000,'orphan',NULL,50)", rTrulyOrphan, "nonexistent-wt");

        var result = staging(LEGACY_SECRET).stage(
                new LegacyTriggerStaging.StageRequest(Map.of(), "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertFalse(result.blocked());
        assertEquals(Map.of("d1", 2L), result.expectedDefinitionsByDomain());
        assertEquals(Map.of("d1", 2L), result.expectedRunsByDomain());
        assertTrue(result.writeTaskResults().stream().anyMatch(
                r -> rSkippedParent.equals(r.sourceId()) && "d1".equals(r.domainId()) && "skipped".equals(r.outcome())));
        assertTrue(result.writeTaskResults().stream().anyMatch(
                r -> rTrulyOrphan.equals(r.sourceId()) && r.domainId() == null && "skipped".equals(r.outcome())));
        assertEquals(5, result.writeTasks().stream().filter(w -> "skipped".equals(w.outcome())).count());
        assertEquals(2, result.writeTaskResults().stream().filter(r -> "skipped".equals(r.outcome())).count());

        // RUNNING write_task landed as enabled=true + paused (definition_changed) under admin-first and listed in pausedWriteTasks!
        assertEquals(1, result.pausedWriteTasks().size());
        var notice = result.pausedWriteTasks().getFirst();
        assertEquals("d1", notice.domainId());
        assertEquals(wtRunning, notice.triggerId());
        assertEquals("0 0 2 * * *", notice.cron());
        assertEquals("admin-first", notice.executorId());
        assertEquals("act-ok", notice.actionId());

        var runningRow = engineDb.queryForMap("SELECT * FROM platform_task WHERE id = ?", UUID.fromString(wtRunning));
        assertEquals("admin-first", runningRow.get("creator_id"));
        assertEquals("ontology", runningRow.get("app_id"));
        assertEquals(Boolean.TRUE, runningRow.get("enabled"));
        assertEquals(LegacyTriggerStaging.WRITE_TASK_PAUSE_CODE, runningRow.get("pause_code"));
        assertNull(runningRow.get("next_run_at"));

        // STOPPED write_task landed as enabled=false, pause_code=null.
        UUID stoppedUuid = LegacyTriggerStaging.deterministicUuid("4.1.9:write_task:d1:" + wtStopped);
        var stoppedRow = engineDb.queryForMap("SELECT * FROM platform_task WHERE id = ?", stoppedUuid);
        assertEquals(Boolean.FALSE, stoppedRow.get("enabled"));
        assertNull(stoppedRow.get("pause_code"));

        // History preserves legacyIdentity=unknown & function execution snapshot!
        var runRow = engineDb.queryForMap("SELECT * FROM platform_task_run WHERE id = ?", UUID.fromString(rOk));
        assertEquals("completed", runRow.get("status"));
        assertEquals("unknown", runRow.get("trigger"));
        assertEquals("unknown", jsonColumn(runRow.get("execution_details")).get("legacyIdentity").asText());
        assertEquals("function:fn-ok", jsonColumn(runRow.get("definition_snapshot"))
                .path("definition").path("content").path("execution").asText());

        // Engine source tables retired.
        assertFalse(LegacyTriggerStaging.tableExists(engineDb, "write_task"));
        assertFalse(LegacyTriggerStaging.tableExists(engineDb, "write_task_result"));
    }

    @Test
    void backfillsDescriptionsAndVerifiesPostTriggerUpgradeState() {
        seedDomain("d1", true);
        // Simulate post-TriggerUpgrade state (predecessor & staging tables dropped, trigger_def/trigger_run populated).
        engineDb.execute("DROP TABLE write_task_result, write_task");
        workbenchDb.execute("DROP TABLE analysis_schedule_rules, analysis_schedule_credentials");
        engineDb.execute("""
                CREATE TABLE trigger_def (id text PRIMARY KEY, domain_id text, description text);
                CREATE TABLE trigger_run (id text PRIMARY KEY, task_id text);
                CREATE TABLE platform_task_credential (domain_id text, creator_id text, sealed_key text, valid boolean);
                """);
        engineDb.update("INSERT INTO trigger_def VALUES ('t1', 'd1', NULL)");
        engineDb.update("INSERT INTO trigger_run VALUES ('r1', 't1')");
        engineDb.update("INSERT INTO platform_task_credential VALUES ('d1', 'u1', NULL, false)");

        var updates = List.of(new LegacyTriggerStaging.DescriptionUpdate("t1", "原规则详细说明"));
        var descResult = staging(LEGACY_SECRET).applyDescriptions(updates);
        assertEquals(1, descResult.updated());
        assertEquals("原规则详细说明", engineDb.queryForObject(
                "SELECT description FROM trigger_def WHERE id = 't1'", String.class));

        var verify = staging(LEGACY_SECRET).verifyPostUpgrade(new LegacyTriggerStaging.VerifyRequest(
                Map.of("d1", 1L), Map.of("d1", 1L), Map.of("d1", 1L), updates));
        assertTrue(verify.verified());
        assertEquals(1, verify.descriptionsVerified());
    }

    @Test
    void stagesAndVerifiesZeroDataSiteWhenTriggerTablesAreNotCreatedYet() {
        seedDomain("d1", true);

        var stageResult = staging(LEGACY_SECRET).stage(
                new LegacyTriggerStaging.StageRequest(Map.of(), "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertFalse(stageResult.blocked());
        assertEquals(Map.of(), stageResult.expectedDefinitionsByDomain());
        assertEquals(Map.of(), stageResult.expectedRunsByDomain());
        assertEquals(Map.of(), stageResult.expectedCredentialsByDomain());
        assertFalse(LegacyTriggerStaging.tableExists(engineDb, "platform_task"));
        assertFalse(LegacyTriggerStaging.tableExists(engineDb, "write_task"));
        assertFalse(LegacyTriggerStaging.tableExists(workbenchDb, "analysis_schedule_rules"));

        // On a zero-data site, TriggerUpgrade apply returns early without creating trigger_def/trigger_run.
        var verifyResult = staging(LEGACY_SECRET).verifyPostUpgrade(new LegacyTriggerStaging.VerifyRequest(
                stageResult.expectedDefinitionsByDomain(),
                stageResult.expectedRunsByDomain(),
                stageResult.expectedCredentialsByDomain(),
                stageResult.descriptionUpdates()));
        assertTrue(verifyResult.verified());
        assertEquals(Map.of(), verifyResult.definitionsByDomain());
        assertEquals(Map.of(), verifyResult.runsByDomain());
        assertEquals(Map.of(), verifyResult.credentialsByDomain());
    }

    @Test
    void refusesNonStandardIntermediateScheduledTasksTableBeforeWritingAnything() {
        seedDomain("d1", true);
        workbenchDb.execute("CREATE TABLE scheduled_tasks (id text PRIMARY KEY)");

        var result = staging(LEGACY_SECRET).stage(
                new LegacyTriggerStaging.StageRequest(Map.of(), "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertTrue(result.blocked());
        assertTrue(result.blockers().stream().anyMatch(msg -> msg.contains("scheduled_tasks")));
        assertTrue(LegacyTriggerStaging.tableExists(workbenchDb, "analysis_schedule_rules"));
    }

    @Test
    void truncatesLongTitlesPausesWhenLegacySecretMissingAndSkipsParameterizedWriteTasks() throws Exception {
        seedDomain("d1", true);
        String key = "ak_missing_secret_user_key_12345678901";
        seedMember("d1", "admin1", true, true, key, "2026-01-01 00:00:00");
        workbenchDb.update("INSERT INTO analysis_schedule_credentials VALUES ('d1','admin1',?,'valid',1000)",
                sealLegacyCredential(key, LEGACY_SECRET));
        String agentUuid = UUID.randomUUID().toString();
        engineDb.update(
                "INSERT INTO governed_product_object VALUES ('d1','AGENT',?,NULL,'助手','ACTIVE',1,'{\"enabled\":true}')",
                agentUuid);
        String longTitle = "标".repeat(240);
        String rId = UUID.randomUUID().toString();
        workbenchDb.update("""
                INSERT INTO analysis_schedule_rules VALUES
                (?,'a1','admin1','d1',?,'','执行指令','1d@08:00',true,NULL,false,NULL,false,NULL,NULL,NULL,1700000000000,1700000001000)
                """, rId, longTitle);

        // Parameterized write_task (v4.1.9 only allowed zero-parameter write functions) & NULL parameters -> both skipped.
        engineDb.update("INSERT INTO function VALUES ('fn-req','d1','OPERATION_WRITE','[{\"name\":\"target\",\"type\":\"TYPE_STRING\"}]')");
        engineDb.update("INSERT INTO action VALUES ('act-req','d1','fn-req','PUBLISHED')");
        engineDb.update("INSERT INTO write_task VALUES (?,'有参写任务','','fn-req','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)",
                UUID.randomUUID().toString());
        engineDb.update("INSERT INTO function VALUES ('fn-null-params','d1','OPERATION_WRITE',NULL)");
        engineDb.update("INSERT INTO action VALUES ('act-null-params','d1','fn-null-params','PUBLISHED')");
        engineDb.update("INSERT INTO write_task VALUES (?,'空参数声明写任务','','fn-null-params','RUNNING','0 0 2 * * *',NULL,'svc-1','d1',1700000000000,1700000001000)",
                UUID.randomUUID().toString());

        // Missing legacy secret -> credential invalidated, active member's rule remains enabled & scheduled for auto-reissue.
        var result = staging("").stage(new LegacyTriggerStaging.StageRequest(
                Map.of("d1", Map.of("a1", agentUuid)), "Asia/Shanghai", "Asia/Shanghai", "svc-1", "zh-CN"));

        assertFalse(result.blocked());
        assertEquals(Map.of("d1", 1L), result.expectedDefinitionsByDomain());
        assertEquals(2, result.writeTasks().stream().filter(w -> "skipped".equals(w.outcome())).count());
        var staged = engineDb.queryForMap("SELECT title, enabled, pause_code, next_run_at FROM platform_task WHERE id = ?",
                UUID.fromString(rId));
        assertEquals(200, staged.get("title").toString().length());
        assertEquals(Boolean.TRUE, staged.get("enabled"));
        assertNull(staged.get("pause_code"));
        assertNotNull(staged.get("next_run_at"));
        assertEquals(LegacyTriggerStaging.deterministicUuid("same-key"),
                LegacyTriggerStaging.deterministicUuid("same-key"));
    }
}
