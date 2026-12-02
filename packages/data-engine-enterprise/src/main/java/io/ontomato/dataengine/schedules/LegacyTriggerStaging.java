package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.array;
import static io.ontomato.dataengine.schedules.ScheduleJson.object;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.core.utils.EnterpriseAuthCrypto;
import io.ontomato.dataengine.migration.OfflineDataEngineMigration;
import io.ontomato.dataengine.service.ParameterForms;
import io.ontomato.dataengine.service.authorization.AuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import javax.sql.DataSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.scheduling.support.CronExpression;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Release-time offline predecessor staging for 4.1.9 -> 5.0 trigger and schedule migration.
 *
 * <p>Converts 4.1.9 schedule credentials, workbench schedule rules, and legacy write tasks/results
 * into the T9 intermediate tables accepted by unmodified {@link TriggerUpgrade}, backfills
 * non-empty legacy descriptions into {@code trigger_def.description} after {@code TriggerUpgrade apply},
 * and verifies post-upgrade counts and retired tables.
 */
public final class LegacyTriggerStaging {
    static final int BLOCKED_EXIT_CODE = 2;
    static final String LEGACY_CREDENTIAL_PREFIX = "stc1.";
    static final String LEGACY_SECRET_ENV = "LEGACY_SCHEDULE_CREDENTIAL_SECRET";
    static final String TARGET_SECRET_ENV = "AGENT_RUNTIME_ONTOLOGY_TOKEN";
    static final String WRITE_TASK_PAUSE_CODE = "definition_changed";
    static final String WRITE_TASK_PAUSE_MESSAGE =
            "4.1.9 写任务无历史执行人，已暂由域管理员承接并暂停，请确认执行人后恢复";
    static final String WRITE_TASK_RECOVERY_HINT =
            "请域管理员前往侧栏或本体能力层「任务触发」确认该任务的执行人与权限后恢复启用";

    private static final UUID UUID_V5_NAMESPACE =
            UUID.fromString("7d3c6745-8c7b-4f7c-b39d-9a4e1e6c3d01");
    private static final int TITLE_MAX_LENGTH = 200;
    private static final int SUMMARY_TEXT_MAX = 160;
    private static final int INTERVAL_MAX = 1000;
    private static final Pattern SIMPLE_INTERVAL = Pattern.compile("^(\\d+)\\s*([mhdMHD])$");
    private static final Pattern CRON_MINUTE_INTERVAL = Pattern.compile("^\\*/(\\d+)$");
    private static final Pattern DAILY_WALL = Pattern.compile("^1\\s*[dD]@(\\d{1,2}):(\\d{2})$");
    private static final Pattern WEEKLY_WALL = Pattern.compile("^7\\s*[dD]@(\\d{1,2}):(\\d{2})/(\\d+)$");
    private static final Pattern MONTHLY_WALL = Pattern.compile("^30\\s*[dD]@(\\d{1,2}):(\\d{2})/(\\d+)$");
    private static final Pattern EMAIL_PATTERN = Pattern.compile("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$");

    private final JdbcTemplate engineDb;
    private final TransactionTemplate engineTx;
    private final JdbcTemplate workbenchDb;
    private final TransactionTemplate workbenchTx;
    private final DomainMemberPolicy memberPolicy;
    private final AuthorizationStore authorizationStore;
    private final EnterpriseAuthCrypto authCrypto;
    private final String legacyCredentialSecret;
    private final String targetOntologyToken;
    private final Clock clock;

    public LegacyTriggerStaging(
            JdbcTemplate engineDb,
            TransactionTemplate engineTx,
            JdbcTemplate workbenchDb,
            TransactionTemplate workbenchTx,
            DomainMemberPolicy memberPolicy,
            AuthorizationStore authorizationStore,
            EnterpriseAuthCrypto authCrypto,
            String legacyCredentialSecret,
            String targetOntologyToken,
            Clock clock) {
        this.engineDb = engineDb;
        this.engineTx = engineTx;
        this.workbenchDb = workbenchDb;
        this.workbenchTx = workbenchTx;
        this.memberPolicy = memberPolicy;
        this.authorizationStore = authorizationStore;
        this.authCrypto = authCrypto;
        this.legacyCredentialSecret = legacyCredentialSecret == null ? "" : legacyCredentialSecret;
        this.targetOntologyToken = targetOntologyToken == null ? "" : targetOntologyToken;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 4 || !List.of("stage", "descriptions", "verify").contains(args[1])) {
            throw new IllegalArgumentException(
                    "Usage: LegacyTriggerStaging <application-class> <stage|descriptions|verify> <input.json> <output.json>");
        }
        String applicationClass = args[0];
        String command = args[1];
        Path inputPath = Path.of(args[2]);
        Path outputPath = Path.of(args[3]);
        int exitCode = 0;

        try (var context = OfflineDataEngineMigration.offlineContext(applicationClass)) {
            context.refresh();
            var engineJdbc = context.getBean(JdbcTemplate.class);
            var engineTransactions = context.getBean(TransactionTemplate.class);
            var memberPolicies = context.getBean(DomainMemberPolicy.class);
            var authStore = context.getBean(AuthorizationStore.class);
            var crypto = context.getBean(EnterpriseAuthCrypto.class);
            var workbenchDataSource = workbenchDataSource();
            var workbenchJdbc = new JdbcTemplate(workbenchDataSource);
            var workbenchTransactions = new TransactionTemplate(new DataSourceTransactionManager(workbenchDataSource));

            var staging = new LegacyTriggerStaging(
                    engineJdbc,
                    engineTransactions,
                    workbenchJdbc,
                    workbenchTransactions,
                    memberPolicies,
                    authStore,
                    crypto,
                    env(LEGACY_SECRET_ENV, ""),
                    env(TARGET_SECRET_ENV, ""),
                    Clock.systemUTC());

            String inputText = Files.readString(inputPath, StandardCharsets.UTF_8);
            Object output;
            switch (command) {
                case "stage" -> {
                    StageRequest request = JSON.parseObject(inputText, StageRequest.class);
                    StageResult result = staging.stage(request);
                    output = result;
                    if (result.blocked()) {
                        exitCode = BLOCKED_EXIT_CODE;
                    }
                }
                case "descriptions" -> {
                    DescriptionRequest request = JSON.parseObject(inputText, DescriptionRequest.class);
                    output = staging.applyDescriptions(request == null || request.updates() == null
                            ? List.of() : request.updates());
                }
                case "verify" -> {
                    VerifyRequest request = JSON.parseObject(inputText, VerifyRequest.class);
                    output = staging.verifyPostUpgrade(request);
                }
                default -> throw new IllegalArgumentException("Unsupported command: " + command);
            }
            try (var writer = Files.newBufferedWriter(
                    outputPath, StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
                writer.write(JSON.toJSONString(output));
                writer.newLine();
            }
        }
        System.exit(exitCode);
    }

    public StageResult stage(StageRequest request) {
        if (request == null) {
            throw new IllegalArgumentException("StageRequest must not be null");
        }
        String nodeZone = ZoneId.of(blankFallback(request.nodeTimeZone(), "Asia/Shanghai")).getId();
        String javaZone = ZoneId.of(blankFallback(request.javaTimeZone(), "Asia/Shanghai")).getId();
        String serviceId = request.serviceId() == null ? "" : request.serviceId().trim();
        String locale = blankFallback(request.locale(), "zh-CN");
        Map<String, Map<String, String>> agentMap =
                request.agentMap() == null ? Map.of() : request.agentMap();

        List<String> blockers = new ArrayList<>();
        checkPredecessorGuards(blockers);

        List<String> domains = engineDb.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class);
        Set<String> domainSet = new HashSet<>(domains);
        List<DomainPolicyCheck> policyChecks = verifyDefaultTriggerCreate(domains, blockers);
        if (!blockers.isEmpty()) {
            return StageResult.blockedResult(blockers, policyChecks);
        }

        boolean hasCredentialsTable = tableExists(workbenchDb, "analysis_schedule_credentials");
        boolean hasRulesTable = tableExists(workbenchDb, "analysis_schedule_rules");
        boolean hasWriteTaskTable = tableExists(engineDb, "write_task");
        boolean hasWriteTaskResultTable = tableExists(engineDb, "write_task_result");

        // 1. Credentials (in-memory decrypt -> hash verify -> re-seal; never written to result JSON).
        List<StagedCredential> stagedCredentials = new ArrayList<>();
        Map<String, Boolean> credentialValid = new HashMap<>();
        List<CredentialOutcome> credentialOutcomes = new ArrayList<>();
        long sourceCredentialCount = 0;
        if (hasCredentialsTable) {
            var rows = workbenchDb.queryForList(
                    "SELECT domain_id, user_id, sealed_key, state FROM analysis_schedule_credentials ORDER BY domain_id, user_id");
            sourceCredentialCount = rows.size();
            for (var row : rows) {
                String domainId = textVal(row, "domain_id");
                String userId = textVal(row, "user_id");
                String sealedKey = textVal(row, "sealed_key");
                String state = textVal(row, "state");
                if (isBlank(domainId) || isBlank(userId) || !domainSet.contains(domainId)) {
                    credentialOutcomes.add(new CredentialOutcome(
                            domainId, userId, "skipped", false, "所属域不存在或成员编号为空，跳过凭据迁移"));
                    continue;
                }
                CredentialEval evaluated = evaluateCredential(domainId, userId, sealedKey, state);
                stagedCredentials.add(new StagedCredential(domainId, userId, evaluated.sealedKey(), evaluated.valid()));
                credentialValid.put(ownerKey(domainId, userId), evaluated.valid());
                credentialOutcomes.add(new CredentialOutcome(
                        domainId, userId, evaluated.outcome(), evaluated.valid(), evaluated.reason()));
            }
        }

        Map<String, Boolean> ensuredInvalidOwners = new LinkedHashMap<>();
        for (StagedCredential cred : stagedCredentials) {
            ensuredInvalidOwners.put(ownerKey(cred.domainId(), cred.creatorId()), cred.valid());
        }

        Instant now = clock.instant();
        Set<UUID> allocatedTaskIds = new HashSet<>();
        List<StagedTask> stagedTasks = new ArrayList<>();
        List<StagedRun> stagedRuns = new ArrayList<>();
        List<DescriptionUpdate> descriptionUpdates = new ArrayList<>();
        List<PausedWriteTaskNotice> pausedWriteTasks = new ArrayList<>();

        // 2. Workbench analysis_schedule_rules -> platform_task(app_id='agents')
        List<RuleOutcome> ruleOutcomes = new ArrayList<>();
        long sourceRuleCount = 0;
        if (hasRulesTable) {
            Map<String, AgentRow> targetAgents = loadTargetAgents();
            var rows = workbenchDb.queryForList("""
                    SELECT id, agent_id, user_id, domain_id, name, description, question,
                           schedule_expression, enabled, notify_email, notify_on_complete,
                           paused_for_credential, last_error, created_at, updated_at
                    FROM analysis_schedule_rules
                    ORDER BY domain_id, id
                    """);
            sourceRuleCount = rows.size();
            for (var row : rows) {
                processScheduleRule(
                        row,
                        domainSet,
                        agentMap,
                        targetAgents,
                        credentialValid,
                        ensuredInvalidOwners,
                        stagedCredentials,
                        allocatedTaskIds,
                        stagedTasks,
                        descriptionUpdates,
                        ruleOutcomes,
                        nodeZone,
                        locale,
                        now);
            }
        }

        // 3. Engine write_task & write_task_result -> platform_task(app_id='ontology') & platform_task_run
        List<WriteTaskOutcome> writeTaskOutcomes = new ArrayList<>();
        Map<String, StagedWriteTaskRef> stagedWriteTasksByOldId = new HashMap<>();
        Map<String, String> writeTaskDomainsByOldId = new HashMap<>();
        long sourceWriteTaskCount = 0;
        if (hasWriteTaskTable) {
            var rows = engineDb.queryForList("""
                    SELECT id, name, description, function_id, status, cron, service_id,
                           domain_id, create_timestamp, modify_timestamp
                    FROM write_task
                    ORDER BY domain_id, id
                    """);
            sourceWriteTaskCount = rows.size();
            for (var row : rows) {
                String rowId = textVal(row, "id");
                String rowDomain = textVal(row, "domain_id");
                if (!isBlank(rowId) && !isBlank(rowDomain)) {
                    writeTaskDomainsByOldId.put(rowId, rowDomain);
                }
                processWriteTask(
                        row,
                        domainSet,
                        serviceId,
                        javaZone,
                        locale,
                        allocatedTaskIds,
                        stagedTasks,
                        stagedWriteTasksByOldId,
                        descriptionUpdates,
                        pausedWriteTasks,
                        writeTaskOutcomes,
                        now);
            }
        }

        List<WriteTaskResultOutcome> writeTaskResultOutcomes = new ArrayList<>();
        Set<UUID> allocatedRunIds = new HashSet<>();
        long sourceWriteTaskResultCount = 0;
        if (hasWriteTaskResultTable) {
            var rows = engineDb.queryForList("""
                    SELECT id, write_task_id, execute_timestamp, result, error, spend_time
                    FROM write_task_result
                    ORDER BY write_task_id, execute_timestamp NULLS LAST, id
                    """);
            sourceWriteTaskResultCount = rows.size();
            for (var row : rows) {
                processWriteTaskResult(
                        row,
                        stagedWriteTasksByOldId,
                        writeTaskDomainsByOldId,
                        allocatedRunIds,
                        stagedRuns,
                        writeTaskResultOutcomes);
            }
        }

        // 4. Commit staging tables & retire source tables in engine DB, then retire workbench source tables.
        engineTx.executeWithoutResult(status -> {
            if (!stagedCredentials.isEmpty()) {
                createPlatformCredentialTable();
                for (StagedCredential cred : stagedCredentials) {
                    int updated = engineDb.update("""
                            UPDATE platform_task_credential
                            SET sealed_key = ?, valid = ?
                            WHERE domain_id = ? AND creator_id = ?
                            """, cred.sealedKey(), cred.valid(), cred.domainId(), cred.creatorId());
                    if (updated == 0) {
                        engineDb.update("""
                                INSERT INTO platform_task_credential (domain_id, creator_id, sealed_key, valid)
                                VALUES (?, ?, ?, ?)
                                """, cred.domainId(), cred.creatorId(), cred.sealedKey(), cred.valid());
                    }
                }
            }
            if (!stagedTasks.isEmpty()) {
                createStagingTaskTables();
                for (StagedTask task : stagedTasks) {
                    engineDb.update("""
                            INSERT INTO platform_task (
                                id, domain_id, creator_id, app_id, title, content, form_revision,
                                summary, revision, frequency, time_zone, enabled, pause_code,
                                pause_message, next_run_at, notify_email, locale, created_at, updated_at
                            ) VALUES (
                                ?, ?, ?, ?, ?, CAST(? AS jsonb), ?, CAST(? AS jsonb), ?,
                                CAST(? AS jsonb), ?, ?, ?, ?, ?, ?, ?, ?, ?
                            )
                            """,
                            task.id(), task.domainId(), task.creatorId(), task.appId(), task.title(),
                            task.contentJson(), task.formRevision(), task.summaryJson(), task.revision(),
                            task.frequencyJson(), task.timeZone(), task.enabled(), task.pauseCode(),
                            task.pauseMessage(), task.nextRunAt(), task.notifyEmail(), task.locale(),
                            task.createdAt(), task.updatedAt());
                }
                for (StagedRun run : stagedRuns) {
                    engineDb.update("""
                            INSERT INTO platform_task_run (
                                id, task_id, definition_snapshot, trigger, status, started_at,
                                finished_at, result_link, execution_details, result, error_code,
                                error_message, spend_time
                            ) VALUES (
                                ?, ?, CAST(? AS jsonb), ?, ?, ?, ?, CAST(? AS jsonb),
                                CAST(? AS jsonb), ?, ?, ?, ?
                            )
                            """,
                            run.id(), run.taskId(), run.definitionSnapshotJson(), run.trigger(),
                            run.status(), run.startedAt(), run.finishedAt(), run.resultLinkJson(),
                            run.executionDetailsJson(), run.result(), run.errorCode(),
                            run.errorMessage(), run.spendTime());
                }
            }
            if (hasWriteTaskResultTable) {
                engineDb.execute("DROP TABLE IF EXISTS write_task_result");
            }
            if (hasWriteTaskTable) {
                engineDb.execute("DROP TABLE IF EXISTS write_task");
            }
        });

        if (hasRulesTable || hasCredentialsTable) {
            workbenchTx.executeWithoutResult(status -> {
                if (hasRulesTable) {
                    workbenchDb.execute("DROP TABLE IF EXISTS analysis_schedule_rules");
                }
                if (hasCredentialsTable) {
                    workbenchDb.execute("DROP TABLE IF EXISTS analysis_schedule_credentials");
                }
            });
        }

        Map<String, Long> expectedDefinitionsByDomain = new LinkedHashMap<>();
        for (StagedTask task : stagedTasks) {
            expectedDefinitionsByDomain.merge(task.domainId(), 1L, Long::sum);
        }
        Map<String, Long> expectedRunsByDomain = new LinkedHashMap<>();
        for (StagedRun run : stagedRuns) {
            expectedRunsByDomain.merge(run.domainId(), 1L, Long::sum);
        }
        Map<String, Long> expectedCredentialsByDomain = new LinkedHashMap<>();
        for (StagedCredential cred : stagedCredentials) {
            expectedCredentialsByDomain.merge(cred.domainId(), 1L, Long::sum);
        }

        List<RetiredTableSummary> retiredTables = List.of(
                new RetiredTableSummary("engine", "write_task_result", hasWriteTaskResultTable, sourceWriteTaskResultCount),
                new RetiredTableSummary("engine", "write_task", hasWriteTaskTable, sourceWriteTaskCount),
                new RetiredTableSummary("workbench", "analysis_schedule_rules", hasRulesTable, sourceRuleCount),
                new RetiredTableSummary("workbench", "analysis_schedule_credentials", hasCredentialsTable, sourceCredentialCount));

        return new StageResult(
                false,
                List.of(),
                policyChecks,
                credentialOutcomes,
                ruleOutcomes,
                writeTaskOutcomes,
                writeTaskResultOutcomes,
                pausedWriteTasks,
                descriptionUpdates,
                retiredTables,
                expectedDefinitionsByDomain,
                expectedRunsByDomain,
                expectedCredentialsByDomain);
    }

    public DescriptionResult applyDescriptions(List<DescriptionUpdate> updates) {
        if (updates == null || updates.isEmpty()) {
            return new DescriptionResult(0);
        }
        int applied = Boolean.TRUE.equals(engineTx.execute(status -> {
            for (DescriptionUpdate update : updates) {
                if (isBlank(update.triggerId()) || isBlank(update.description())) {
                    throw new IllegalArgumentException("Invalid description update entry");
                }
                int count = engineDb.update(
                        "UPDATE trigger_def SET description = ? WHERE id = ?",
                        update.description(), update.triggerId());
                if (count != 1) {
                    throw new IllegalStateException(
                            "Expected exactly one trigger_def row for description backfill: " + update.triggerId());
                }
            }
            return Boolean.TRUE;
        })) ? updates.size() : 0;
        return new DescriptionResult(applied);
    }

    public VerifyResult verifyPostUpgrade(VerifyRequest request) {
        List<String> problems = new ArrayList<>();
        for (String table : List.of("write_task", "write_task_result", "platform_task", "platform_task_run")) {
            if (tableExists(engineDb, table)) {
                problems.add("Engine table still exists after upgrade: " + table);
            }
        }
        for (String table : List.of("analysis_schedule_rules", "analysis_schedule_credentials")) {
            if (tableExists(workbenchDb, table)) {
                problems.add("Workbench table still exists after upgrade: " + table);
            }
        }

        Map<String, Long> expectedDefs =
                request.expectedDefinitionsByDomain() == null ? Map.of() : request.expectedDefinitionsByDomain();
        Map<String, Long> expectedRuns =
                request.expectedRunsByDomain() == null ? Map.of() : request.expectedRunsByDomain();
        Map<String, Long> expectedCreds =
                request.expectedCredentialsByDomain() == null ? Map.of() : request.expectedCredentialsByDomain();

        Map<String, Long> actualDefs = tableExists(engineDb, "trigger_def")
                ? domainCounts(engineDb, "SELECT domain_id, COUNT(*) FROM trigger_def GROUP BY domain_id ORDER BY domain_id")
                : Map.of();
        Map<String, Long> actualRuns = tableExists(engineDb, "trigger_run")
                ? domainCounts(engineDb, """
                        SELECT t.domain_id, COUNT(*) FROM trigger_run r
                        JOIN trigger_def t ON t.id = r.task_id
                        GROUP BY t.domain_id ORDER BY t.domain_id
                        """)
                : Map.of();
        Map<String, Long> actualCreds = tableExists(engineDb, "platform_task_credential")
                ? domainCounts(engineDb, "SELECT domain_id, COUNT(*) FROM platform_task_credential GROUP BY domain_id ORDER BY domain_id")
                : Map.of();

        if (!expectedDefs.equals(actualDefs)) {
            problems.add("trigger_def count mismatch: expected=" + expectedDefs + ", actual=" + actualDefs);
        }
        if (!expectedRuns.equals(actualRuns)) {
            problems.add("trigger_run count mismatch: expected=" + expectedRuns + ", actual=" + actualRuns);
        }
        if (!expectedCreds.equals(actualCreds)) {
            problems.add("platform_task_credential count mismatch: expected=" + expectedCreds + ", actual=" + actualCreds);
        }

        List<DescriptionUpdate> expectedDescriptions =
                request.descriptionUpdates() == null ? List.of() : request.descriptionUpdates();
        if (!expectedDescriptions.isEmpty()) {
            if (!tableExists(engineDb, "trigger_def")) {
                problems.add("trigger_def missing while verifying description updates");
            } else {
                for (DescriptionUpdate update : expectedDescriptions) {
                    var rows = engineDb.queryForList(
                            "SELECT description FROM trigger_def WHERE id = ?", String.class, update.triggerId());
                    if (rows.size() != 1 || !Objects.equals(update.description(), rows.getFirst())) {
                        problems.add("trigger_def description mismatch for " + update.triggerId());
                    }
                }
            }
        }

        if (!problems.isEmpty()) {
            throw new IllegalStateException("Post-upgrade trigger verification failed:\n" + String.join("\n", problems));
        }
        return new VerifyResult(true, actualDefs, actualRuns, actualCreds, expectedDescriptions.size());
    }

    private void checkPredecessorGuards(List<String> blockers) {
        if (tableExists(workbenchDb, "scheduled_tasks")) {
            blockers.add("工作台库存在非标准 4.1.9 补丁表 scheduled_tasks，无法按通用 4.1.9 规则自动转换");
        }
        if (tableExists(workbenchDb, "scheduled_task_runs") && countRows(workbenchDb, "scheduled_task_runs") > 0) {
            blockers.add("工作台库存在非空补丁表 scheduled_task_runs，无法按通用 4.1.9 规则自动转换");
        }
        if (tableExists(workbenchDb, "scheduled_task_credentials")) {
            blockers.add("工作台库存在非标准 4.1.9 补丁表 scheduled_task_credentials，无法按通用 4.1.9 规则自动转换");
        }
        if (tableExists(engineDb, "platform_task")) {
            blockers.add("引擎库已存在 platform_task 表，请确认未重复运行或先恢复停写点备份");
        }
        if (tableExists(engineDb, "trigger_def") && countRows(engineDb, "trigger_def") > 0) {
            blockers.add("引擎库已存在非空 trigger_def 表，请确认未重复运行或先恢复停写点备份");
        }
    }

    private List<DomainPolicyCheck> verifyDefaultTriggerCreate(List<String> domains, List<String> blockers) {
        List<DomainPolicyCheck> checks = new ArrayList<>();
        if (!tableExists(engineDb, "object_policy_grant")) {
            blockers.add("权限换算阶段（work_item-51829473）尚未运行：缺少 object_policy_grant 表");
            return checks;
        }
        for (String domainId : domains) {
            PolicyRef policy;
            try {
                policy = memberPolicy.require(domainId);
            } catch (RuntimeException missingPolicy) {
                checks.add(new DomainPolicyCheck(domainId, null, false));
                blockers.add("权限换算阶段（work_item-51829473）尚未运行或域 " + domainId + " 缺少域成员默认对象策略");
                continue;
            }
            var grants = authorizationStore.policyCreateGrants(
                    domainId, Set.of(policy.policyId()), Set.of(Kind.TRIGGER));
            boolean present = !grants.isEmpty();
            checks.add(new DomainPolicyCheck(domainId, policy.policyId(), present));
            if (!present) {
                blockers.add("权限换算阶段（work_item-51829473）尚未运行或未给域 " + domainId
                        + " 的域成员默认对象策略（" + policy.policyId() + "）补齐「任务触发·新建」（TRIGGER/CREATE）");
            }
        }
        return checks;
    }

    private CredentialEval evaluateCredential(String domainId, String userId, String sealedKey, String state) {
        if (!"valid".equals(state)) {
            return new CredentialEval(null, false, "invalidated", "源凭据状态为 " + state + "，落库为失效待登录重签");
        }
        if (isBlank(sealedKey) || !sealedKey.startsWith(LEGACY_CREDENTIAL_PREFIX)) {
            return new CredentialEval(null, false, "invalidated", "源凭据密文缺失或格式非 stc1.，落库为失效待登录重签");
        }
        if (isBlank(legacyCredentialSecret)) {
            return new CredentialEval(null, false, "invalidated",
                    "源部署缺少 ONTOMATO_MODEL_RUNTIME_TOKEN，无法解密旧凭据，落库为失效待登录重签");
        }
        String rawKey = openLegacyCredential(sealedKey, legacyCredentialSecret);
        if (isBlank(rawKey)) {
            return new CredentialEval(null, false, "invalidated",
                    "旧凭据无法使用源 ONTOMATO_MODEL_RUNTIME_TOKEN 解密，落库为失效待登录重签");
        }
        if (!acceptsCredential(rawKey, domainId, userId)) {
            return new CredentialEval(null, false, "invalidated",
                    "旧凭据未通过成员哈希核验或成员已停用/退域，落库为失效待登录重签");
        }
        if (isBlank(targetOntologyToken)) {
            throw new IllegalStateException("Missing target AGENT_RUNTIME_ONTOLOGY_TOKEN for credential re-sealing");
        }
        String resealed = UserCredentials.seal(rawKey, targetOntologyToken);
        return new CredentialEval(resealed, true, "converted", "已在内存中核验并重封为 5.0 后台凭据");
    }

    /** Exact decryption matching v4.1.9 workbench-server schedule-credentials.ts (stc1. + Base64URL(nonce[12]||tag[16]||ct)). */
    static String openLegacyCredential(String sealed, String secret) {
        if (sealed == null || secret == null || secret.isEmpty() || !sealed.startsWith(LEGACY_CREDENTIAL_PREFIX)) {
            return null;
        }
        try {
            byte[] bytes = Base64.getUrlDecoder().decode(sealed.substring(LEGACY_CREDENTIAL_PREFIX.length()));
            if (bytes.length < 28) {
                return null;
            }
            byte[] key = MessageDigest.getInstance("SHA-256")
                    .digest(("workbench-scheduled-credential-v1\0" + secret).getBytes(StandardCharsets.UTF_8));
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, bytes, 0, 12));
            byte[] cipherAndTag = ByteBuffer.allocate(bytes.length - 12)
                    .put(bytes, 28, bytes.length - 28)
                    .put(bytes, 12, 16)
                    .array();
            return new String(cipher.doFinal(cipherAndTag), StandardCharsets.UTF_8);
        } catch (Exception unreadable) {
            return null;
        }
    }

    private boolean acceptsCredential(String rawKey, String domainId, String userId) {
        String hash = authCrypto.hashApiKey(rawKey);
        var matches = engineDb.queryForList("""
                SELECT m.domain_id, m.user_id, u.active, u.enable
                FROM sys_domain_membership m
                JOIN sys_user u ON u.id = m.user_id
                JOIN sys_domain d ON d.id = m.domain_id
                WHERE m.api_key_hash = ? OR m.internal_api_key_hash = ?
                """, hash, hash);
        if (matches.size() != 1) {
            return false;
        }
        var row = matches.getFirst();
        return domainId.equals(textVal(row, "domain_id"))
                && userId.equals(textVal(row, "user_id"))
                && intEquals(row.get("active"), 1)
                && intEquals(row.get("enable"), 1);
    }

    private void processScheduleRule(
            Map<String, Object> row,
            Set<String> domainSet,
            Map<String, Map<String, String>> agentMap,
            Map<String, AgentRow> targetAgents,
            Map<String, Boolean> credentialValid,
            Map<String, Boolean> ensuredInvalidOwners,
            List<StagedCredential> stagedCredentials,
            Set<UUID> allocatedTaskIds,
            List<StagedTask> stagedTasks,
            List<DescriptionUpdate> descriptionUpdates,
            List<RuleOutcome> outcomes,
            String nodeZone,
            String locale,
            Instant now) {
        String oldId = textVal(row, "id");
        String domainId = textVal(row, "domain_id");
        String userId = textVal(row, "user_id");
        String oldAgentId = textVal(row, "agent_id");
        String name = textVal(row, "name");
        String description = textVal(row, "description");
        String question = textVal(row, "question");
        String scheduleExpr = textVal(row, "schedule_expression");
        boolean enabled = boolVal(row.get("enabled"));
        String rawNotifyEmail = textVal(row, "notify_email");
        boolean notifyOnComplete = boolVal(row.get("notify_on_complete"));
        boolean pausedForCredential = boolVal(row.get("paused_for_credential"));
        String lastError = textVal(row, "last_error");

        if (isBlank(oldId) || isBlank(domainId) || !domainSet.contains(domainId) || isBlank(userId)) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId, "所属域不存在或规则/用户编号缺失"));
            return;
        }

        // Resolve agent ID via identity-map.jsonl ("agent") and confirm existence in target assistant_agents.
        String mappedAgentId = agentMap.getOrDefault(domainId, Map.of()).get(oldAgentId);
        if (isBlank(mappedAgentId) || parseUuidOrNull(mappedAgentId) == null) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId,
                    "源智能体 " + oldAgentId + " 在编号对照（identity-map.jsonl）中无有效目标 UUID"));
            return;
        }
        AgentRow targetAgent = targetAgents.get(domainId + "\0" + mappedAgentId);
        if (targetAgent == null) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId,
                    "目标智能体 " + mappedAgentId + " 在同域 assistant_agents 中不存在"));
            return;
        }

        ObjectNode frequency = parseLegacyScheduleExpression(scheduleExpr);
        if (frequency == null) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId,
                    "定时表达式无法等价转换为 5.0 频率结构：" + scheduleExpr));
            return;
        }

        String instruction = !isBlank(question) ? question.trim() : (!isBlank(name) ? name.trim() : "");
        if (instruction.isEmpty()) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId, "规则指令与名称均为空，无法转换为智能体任务"));
            return;
        }

        List<String> notes = new ArrayList<>();
        String rawTitle = !isBlank(name) ? name.trim() : firstNonBlankLine(instruction);
        if (rawTitle.isEmpty()) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId, "无法提取有效任务标题"));
            return;
        }
        String title = rawTitle;
        if (title.length() > TITLE_MAX_LENGTH) {
            title = title.substring(0, TITLE_MAX_LENGTH);
            notes.add("标题超 200 字已截断");
        }

        String notifyEmail = null;
        if (notifyOnComplete) {
            if (!isBlank(rawNotifyEmail)) {
                String trimmed = rawNotifyEmail.trim();
                if (trimmed.length() > 320 || !EMAIL_PATTERN.matcher(trimmed).matches()) {
                    outcomes.add(RuleOutcome.skipped(domainId, oldId,
                            "已开启完成通知但邮箱格式不符合 5.0 校验要求：" + trimmed));
                    return;
                }
                notifyEmail = trimmed;
            }
        } else if (!isBlank(rawNotifyEmail)) {
            notes.add("源规则未开启完成通知，已忽略残留通知邮箱");
        }

        UUID targetId = resolveUniqueUuid(oldId, "4.1.9:analysis_schedule_rules:" + domainId + ":" + oldId, allocatedTaskIds);
        if (targetId == null) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId, "目标任务 UUID 与其他规则冲突"));
            return;
        }

        ObjectNode content = object("agentId", mappedAgentId, "instruction", instruction);
        boolean zh = locale.toLowerCase(Locale.ROOT).startsWith("zh");
        ArrayNode summary = array();
        summary.add(object("key", "agentId", "label", zh ? "智能体" : "Agent", "value", targetAgent.name()));
        summary.add(object("key", "instruction", "label", zh ? "指令" : "Instruction",
                "value", truncate(instruction, SUMMARY_TEXT_MAX)));

        TaskDefinition definition = new TaskDefinition(
                title, "agents", content, "agents-v1", frequency, nodeZone, notifyEmail, null, "application", null);
        try {
            definition.validate();
        } catch (RuntimeException invalid) {
            outcomes.add(RuleOutcome.skipped(domainId, oldId, "未通过 5.0 任务定义校验：" + invalid.getMessage()));
            return;
        }

        boolean activeMember = isActiveMember(domainId, userId);
        boolean credValid = Boolean.TRUE.equals(credentialValid.get(ownerKey(domainId, userId)));
        boolean targetEnabled;
        String pauseCode = null;
        String pauseMessage = null;
        Timestamp nextRunAt = null;

        if (pausedForCredential) {
            targetEnabled = true;
            if (!activeMember) {
                pauseCode = "creator_unavailable";
                pauseMessage = "Trigger executor is no longer an active domain member";
                notes.add("所属成员已停用或退域，置 creator_unavailable 暂停");
            } else if (!targetAgent.enabled()) {
                pauseCode = "target_unavailable";
                pauseMessage = "Agent disabled";
                notes.add("目标智能体已停用，置 target_unavailable 暂停");
            } else {
                pauseCode = "credential_invalid";
                pauseMessage = !isBlank(lastError) ? lastError : "The executor's background credential is invalid";
                notes.add("沿用原凭据失效暂停态，待用户登录后自动恢复");
                ensureInvalidCredentialRow(domainId, userId, ensuredInvalidOwners, stagedCredentials);
            }
        } else if (!enabled) {
            targetEnabled = false;
        } else {
            targetEnabled = true;
            if (!activeMember) {
                pauseCode = "creator_unavailable";
                pauseMessage = "Trigger executor is no longer an active domain member";
                notes.add("所属成员已停用或退域，置 creator_unavailable 暂停");
            } else if (!targetAgent.enabled()) {
                pauseCode = "target_unavailable";
                pauseMessage = "Agent disabled";
                notes.add("目标智能体已停用，置 target_unavailable 暂停");
            } else if (!credValid) {
                pauseCode = "credential_invalid";
                pauseMessage = "The executor's background credential is invalid";
                notes.add("无有效后台凭据，置 credential_invalid 暂停待登录重签");
                ensureInvalidCredentialRow(domainId, userId, ensuredInvalidOwners, stagedCredentials);
            } else {
                nextRunAt = Timestamp.from(definition.next(now, now));
            }
        }

        Timestamp createdAt = millisOrFallback(row.get("created_at"), now);
        Timestamp updatedAt = millisOrFallback(row.get("updated_at"), createdAt.toInstant());

        allocatedTaskIds.add(targetId);
        stagedTasks.add(new StagedTask(
                targetId,
                domainId,
                userId,
                "agents",
                title,
                content.toString(),
                "agents-v1",
                summary.toString(),
                1L,
                frequency.toString(),
                nodeZone,
                targetEnabled,
                pauseCode,
                pauseMessage,
                nextRunAt,
                notifyEmail,
                locale,
                createdAt,
                updatedAt));

        if (!isBlank(description)) {
            descriptionUpdates.add(new DescriptionUpdate(targetId.toString(), description));
        }

        String detail = "已转换至目标智能体 " + mappedAgentId
                + (pauseCode == null ? (targetEnabled ? "（已启用）" : "（已停用）") : "（暂停：" + pauseCode + "）")
                + (notes.isEmpty() ? "" : "；" + String.join("，", notes));
        outcomes.add(new RuleOutcome(domainId, oldId, targetId.toString(), "converted", pauseCode, detail));
    }

    private void processWriteTask(
            Map<String, Object> row,
            Set<String> domainSet,
            String expectedServiceId,
            String javaZone,
            String locale,
            Set<UUID> allocatedTaskIds,
            List<StagedTask> stagedTasks,
            Map<String, StagedWriteTaskRef> stagedWriteTasksByOldId,
            List<DescriptionUpdate> descriptionUpdates,
            List<PausedWriteTaskNotice> pausedWriteTasks,
            List<WriteTaskOutcome> outcomes,
            Instant now) {
        String oldId = textVal(row, "id");
        String domainId = textVal(row, "domain_id");
        String name = textVal(row, "name");
        String description = textVal(row, "description");
        String functionId = textVal(row, "function_id");
        String status = textVal(row, "status");
        String cron = textVal(row, "cron");
        String taskServiceId = textVal(row, "service_id");
        String normalizedTaskServiceId = taskServiceId == null ? "" : taskServiceId.trim();

        if (isBlank(oldId) || isBlank(domainId) || !domainSet.contains(domainId)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(), "所属域不存在或写任务编号缺失"));
            return;
        }
        if (!expectedServiceId.equals(normalizedTaskServiceId)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(),
                    "write_task.service_id（" + normalizedTaskServiceId + "）与当前部署 SERVICE_ID（" + expectedServiceId + "）不一致"));
            return;
        }
        if (!"RUNNING".equals(status) && !"STOPPED".equals(status)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(),
                    "不支持的旧写任务状态：" + status));
            return;
        }
        if (isBlank(cron)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(), "Cron 表达式为空"));
            return;
        }
        try {
            CronExpression parsedCron = CronExpression.parse(cron.trim());
            if (parsedCron.next(now.atZone(ZoneId.of(javaZone))) == null) {
                outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(),
                        "Cron 表达式无未来触发时刻：" + cron));
                return;
            }
        } catch (IllegalArgumentException badCron) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(),
                    "无效的 Spring Cron 表达式（" + cron + "）：" + badCron.getMessage()));
            return;
        }

        if (isBlank(functionId)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(), "缺少 function_id"));
            return;
        }

        List<String> publishedActions = engineDb.queryForList(
                "SELECT id FROM action WHERE domain_id = ? AND function_id = ? AND status = 'PUBLISHED' ORDER BY id",
                String.class, domainId, functionId);
        if (publishedActions.isEmpty()) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, List.of(),
                    "直调写函数无同域已发布包装动作（0 个），不自动代造动作；原定义及历史已归档，请管理员按需绑定动作后重建"));
            return;
        }
        if (publishedActions.size() > 1) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "写函数存在多个同域已发布包装动作 " + publishedActions + "，不猜测归属；原定义及历史已归档，请管理员确认后重建"));
            return;
        }
        String actionId = publishedActions.getFirst();

        var fnRows = engineDb.queryForList(
                "SELECT operation, parameters FROM function WHERE id = ? AND domain_id = ?",
                functionId, domainId);
        if (fnRows.size() != 1) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "包装动作 " + actionId + " 关联的同域函数不存在"));
            return;
        }
        String operation = textVal(fnRows.getFirst(), "operation");
        if (!Function.OPERATION_WRITE.equals(operation)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联函数并非写函数（operation=" + operation + "）"));
            return;
        }
        String rawParams = textVal(fnRows.getFirst(), "parameters");
        if (isBlank(rawParams)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联写函数缺少有效参数声明（function.parameters 为空），无法通过 5.0 动作参数校验"));
            return;
        }
        List<Parameter> parameters;
        try {
            parameters = JSON.parseArray(rawParams, Parameter.class);
        } catch (RuntimeException malformed) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联写函数参数声明 JSON 无法解析，原定义及历史已归档"));
            return;
        }
        if (parameters == null) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联写函数缺少有效参数声明数组（function.parameters），无法通过 5.0 动作参数校验"));
            return;
        }
        if (Parameter.hasFileParameter(parameters)
                || parameters.stream().anyMatch(p -> "TYPE_VECTOR".equals(p.getType()))) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联动作含文件/旧向量文件参数，5.0 任务触发不支持执行"));
            return;
        }
        if (!parameters.isEmpty()) {
            List<String> paramNames = parameters.stream().map(Parameter::getName).toList();
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联写函数包含参数 " + paramNames + "，4.1.9 旧写任务无参数值且仅支持无参写函数，不猜测参数值；原定义及历史已归档"));
            return;
        }

        ObjectNode content = object("execution", "function:" + functionId);
        var parsedParams = ParameterForms.scheduled(
                parameters, "parameter:", content, ZoneId.of(javaZone), Instant.EPOCH, "/content/", locale);
        if (!parsedParams.errors().isEmpty()) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "关联动作未通过 5.0 定时参数校验：" + parsedParams.errors()));
            return;
        }

        String adminUserId = selectDomainAdministrator(domainId);
        if (isBlank(adminUserId)) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "目标域无在职活跃域管理员，无法承接无历史执行人的写任务"));
            return;
        }

        UUID targetId = resolveUniqueUuid(oldId, "4.1.9:write_task:" + domainId + ":" + oldId, allocatedTaskIds);
        if (targetId == null) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "目标任务 UUID 与其他任务冲突"));
            return;
        }

        String rawTitle = !isBlank(name) ? name.trim() : "Scheduled function " + functionId;
        String title = rawTitle.length() > TITLE_MAX_LENGTH ? rawTitle.substring(0, TITLE_MAX_LENGTH) : rawTitle;
        ObjectNode frequency = object("kind", "cron", "expression", cron.trim());
        ArrayNode summary = array();
        summary.add(object("key", "execution", "label", "Execute", "value", truncate(functionId, SUMMARY_TEXT_MAX)));

        TaskDefinition definition = new TaskDefinition(
                title, "ontology", content, "ontology-v1", frequency, javaZone, null, null, "application", null);
        try {
            definition.validate();
        } catch (RuntimeException invalid) {
            outcomes.add(WriteTaskOutcome.skipped(domainId, oldId, functionId, status, publishedActions,
                    "未通过 5.0 任务定义校验：" + invalid.getMessage()));
            return;
        }

        boolean wasRunning = "RUNNING".equals(status);
        String pauseCode = wasRunning ? WRITE_TASK_PAUSE_CODE : null;
        String pauseMessage = wasRunning ? WRITE_TASK_PAUSE_MESSAGE : null;
        Timestamp createdAt = millisOrFallback(row.get("create_timestamp"), now);
        Timestamp updatedAt = millisOrFallback(row.get("modify_timestamp"), createdAt.toInstant());

        allocatedTaskIds.add(targetId);
        stagedTasks.add(new StagedTask(
                targetId,
                domainId,
                adminUserId,
                "ontology",
                title,
                content.toString(),
                "ontology-v1",
                summary.toString(),
                1L,
                frequency.toString(),
                javaZone,
                wasRunning,
                pauseCode,
                pauseMessage,
                null,
                null,
                locale,
                createdAt,
                updatedAt));

        if (!isBlank(description)) {
            descriptionUpdates.add(new DescriptionUpdate(targetId.toString(), description));
        }
        if (wasRunning) {
            pausedWriteTasks.add(new PausedWriteTaskNotice(
                    domainId,
                    oldId,
                    targetId.toString(),
                    title,
                    cron.trim(),
                    javaZone,
                    actionId,
                    adminUserId,
                    WRITE_TASK_PAUSE_MESSAGE,
                    WRITE_TASK_RECOVERY_HINT));
        }

        stagedWriteTasksByOldId.put(oldId, new StagedWriteTaskRef(
                targetId, domainId, adminUserId, functionId, title, frequency, summary, javaZone, locale));

        String detail = wasRunning
                ? "已挂接动作 " + actionId + " 并暂由域管理员 " + adminUserId + " 承接，默认暂停待确认执行人后恢复"
                : "已挂接动作 " + actionId + " 并由域管理员 " + adminUserId + " 承接（保持停用）";
        outcomes.add(new WriteTaskOutcome(
                domainId, oldId, targetId.toString(), functionId, actionId, adminUserId, status, "converted", pauseCode, detail));
    }

    private void processWriteTaskResult(
            Map<String, Object> row,
            Map<String, StagedWriteTaskRef> stagedWriteTasksByOldId,
            Map<String, String> writeTaskDomainsByOldId,
            Set<UUID> allocatedRunIds,
            List<StagedRun> stagedRuns,
            List<WriteTaskResultOutcome> outcomes) {
        String oldId = textVal(row, "id");
        String oldTaskId = textVal(row, "write_task_id");
        StagedWriteTaskRef parent = stagedWriteTasksByOldId.get(oldTaskId);
        if (parent == null) {
            outcomes.add(new WriteTaskResultOutcome(
                    writeTaskDomainsByOldId.get(oldTaskId), oldId, oldTaskId, null, "skipped",
                    "所属旧写任务不存在或未转换，执行历史已原样归档"));
            return;
        }
        if (isBlank(oldId) || row.get("execute_timestamp") == null) {
            outcomes.add(new WriteTaskResultOutcome(parent.domainId(), oldId, oldTaskId, null, "skipped",
                    "执行历史缺少编号或执行时间戳，已原样归档"));
            return;
        }
        long startedMs = ((Number) row.get("execute_timestamp")).longValue();
        long spendMs = row.get("spend_time") == null ? 0L : Math.max(0L, ((Number) row.get("spend_time")).longValue());
        UUID runId = resolveUniqueUuid(
                oldId, "4.1.9:write_task_result:" + parent.domainId() + ":" + oldId, allocatedRunIds);
        if (runId == null) {
            outcomes.add(new WriteTaskResultOutcome(parent.domainId(), oldId, oldTaskId, null, "skipped",
                    "目标运行记录 UUID 冲突，已原样归档"));
            return;
        }
        String error = textVal(row, "error");
        String result = textVal(row, "result");
        boolean failed = error != null;

        ObjectNode snapshotDefinition = object(
                "title", parent.title(),
                "appId", "ontology",
                "formRevision", "ontology-v1",
                "content", object("execution", "function:" + parent.functionId()),
                "frequency", parent.frequency(),
                "timeZone", parent.timeZone(),
                "notifyEmail", null);
        ObjectNode snapshot = object(
                "domainId", parent.domainId(),
                "creatorId", parent.creatorId(),
                "taskRevision", 1,
                "locale", parent.locale(),
                "summary", parent.summary(),
                "definition", snapshotDefinition);
        ObjectNode resultLink = object(
                "appId", "ontology",
                "path", "/schedules?taskId=" + parent.taskId() + "&runId=" + runId);
        ObjectNode executionDetails = object("legacyIdentity", "unknown");

        allocatedRunIds.add(runId);
        stagedRuns.add(new StagedRun(
                runId,
                parent.taskId(),
                parent.domainId(),
                snapshot.toString(),
                "unknown",
                failed ? "failed" : "completed",
                Timestamp.from(Instant.ofEpochMilli(startedMs)),
                Timestamp.from(Instant.ofEpochMilli(startedMs + spendMs)),
                resultLink.toString(),
                executionDetails.toString(),
                result,
                failed ? "run_failed" : null,
                error,
                spendMs));

        outcomes.add(new WriteTaskResultOutcome(
                parent.domainId(), oldId, oldTaskId, runId.toString(), "converted", "已转换并挂接至目标任务触发历史"));
    }

    /** Exact parser matching v4.1.9 schedule-parser.ts to 5.0 TaskDefinition frequency JSON; returns null when non-equivalent. */
    static ObjectNode parseLegacyScheduleExpression(String expression) {
        if (expression == null) {
            return null;
        }
        String trimmed = expression.trim();
        if (trimmed.isEmpty()) {
            return null;
        }

        var simple = SIMPLE_INTERVAL.matcher(trimmed);
        if (simple.matches()) {
            Integer every = parseBoundedInt(simple.group(1), 1, INTERVAL_MAX);
            if (every == null) {
                return null;
            }
            String unit = switch (simple.group(2).toLowerCase(Locale.ROOT)) {
                case "m" -> "minute";
                case "h" -> "hour";
                case "d" -> "day";
                default -> null;
            };
            return unit == null ? null : object("kind", "interval", "every", every, "unit", unit);
        }

        var cronMin = CRON_MINUTE_INTERVAL.matcher(trimmed);
        if (cronMin.matches()) {
            Integer every = parseBoundedInt(cronMin.group(1), 1, INTERVAL_MAX);
            return every == null ? null : object("kind", "interval", "every", every, "unit", "minute");
        }

        var daily = DAILY_WALL.matcher(trimmed);
        if (daily.matches()) {
            String time = normalizeWallTime(daily.group(1), daily.group(2));
            return time == null ? null : object("kind", "daily", "time", time);
        }

        var weekly = WEEKLY_WALL.matcher(trimmed);
        if (weekly.matches()) {
            String time = normalizeWallTime(weekly.group(1), weekly.group(2));
            Integer weekday = parseBoundedInt(weekly.group(3), 1, 7);
            return (time == null || weekday == null)
                    ? null : object("kind", "weekly", "weekday", weekday, "time", time);
        }

        var monthly = MONTHLY_WALL.matcher(trimmed);
        if (monthly.matches()) {
            String time = normalizeWallTime(monthly.group(1), monthly.group(2));
            Integer day = parseBoundedInt(monthly.group(3), 1, 31);
            return (time == null || day == null)
                    ? null : object("kind", "monthly", "day", day, "time", time);
        }

        return null;
    }

    private static String normalizeWallTime(String hourStr, String minuteStr) {
        Integer hour = parseBoundedInt(hourStr, 0, 23);
        Integer minute = parseBoundedInt(minuteStr, 0, 59);
        if (hour == null || minute == null) {
            return null;
        }
        return String.format(Locale.ROOT, "%02d:%02d", hour, minute);
    }

    private static Integer parseBoundedInt(String raw, int min, int max) {
        try {
            int value = Integer.parseInt(raw);
            return value >= min && value <= max ? value : null;
        } catch (NumberFormatException overflow) {
            return null;
        }
    }

    static UUID deterministicUuid(String name) {
        try {
            MessageDigest sha1 = MessageDigest.getInstance("SHA-1");
            ByteBuffer ns = ByteBuffer.allocate(16)
                    .putLong(UUID_V5_NAMESPACE.getMostSignificantBits())
                    .putLong(UUID_V5_NAMESPACE.getLeastSignificantBits());
            sha1.update(ns.array());
            sha1.update(name.getBytes(StandardCharsets.UTF_8));
            byte[] hash = sha1.digest();
            hash[6] = (byte) ((hash[6] & 0x0f) | 0x50);
            hash[8] = (byte) ((hash[8] & 0x3f) | 0x80);
            ByteBuffer out = ByteBuffer.wrap(hash, 0, 16);
            return new UUID(out.getLong(), out.getLong());
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private static UUID resolveUniqueUuid(String rawId, String fallbackName, Set<UUID> allocated) {
        UUID parsed = parseUuidOrNull(rawId);
        UUID candidate = parsed != null ? parsed : deterministicUuid(fallbackName);
        return allocated.contains(candidate) ? null : candidate;
    }

    private static UUID parseUuidOrNull(String raw) {
        if (isBlank(raw)) {
            return null;
        }
        try {
            return UUID.fromString(raw.trim());
        } catch (IllegalArgumentException notUuid) {
            return null;
        }
    }

    private Map<String, AgentRow> loadTargetAgents() {
        Map<String, AgentRow> agents = new HashMap<>();
        if (!tableExists(workbenchDb, "assistant_agents")) {
            return agents;
        }
        for (var row : workbenchDb.queryForList("SELECT id, domain_id, name, enabled FROM assistant_agents")) {
            String id = textVal(row, "id");
            String domainId = textVal(row, "domain_id");
            if (!isBlank(id) && !isBlank(domainId)) {
                agents.put(domainId + "\0" + id, new AgentRow(id, domainId,
                        blankFallback(textVal(row, "name"), id), boolVal(row.get("enabled"))));
            }
        }
        return agents;
    }

    private boolean isActiveMember(String domainId, String userId) {
        var rows = engineDb.queryForList("""
                SELECT 1
                FROM sys_domain_membership m
                JOIN sys_user u ON u.id = m.user_id
                WHERE m.domain_id = ? AND m.user_id = ? AND u.active = 1 AND u.enable = 1
                """, Integer.class, domainId, userId);
        return !rows.isEmpty();
    }

    private String selectDomainAdministrator(String domainId) {
        var roleAdmins = engineDb.queryForList("""
                SELECT m.user_id
                FROM sys_domain_membership m
                JOIN sys_user u ON u.id = m.user_id
                JOIN sys_role_user_rlt ru ON ru.user_id = m.user_id
                JOIN sys_role r ON r.id = ru.role_id AND r.domain_id = m.domain_id AND r.role_type = 1
                WHERE m.domain_id = ? AND u.active = 1 AND u.enable = 1
                ORDER BY m.create_time ASC NULLS LAST, m.user_id ASC
                """, String.class, domainId);
        if (!roleAdmins.isEmpty()) {
            return roleAdmins.getFirst();
        }
        var flagAdmins = engineDb.queryForList("""
                SELECT m.user_id
                FROM sys_domain_membership m
                JOIN sys_user u ON u.id = m.user_id
                WHERE m.domain_id = ? AND m.is_admin = 1 AND u.active = 1 AND u.enable = 1
                ORDER BY m.create_time ASC NULLS LAST, m.user_id ASC
                """, String.class, domainId);
        return flagAdmins.isEmpty() ? null : flagAdmins.getFirst();
    }

    private void ensureInvalidCredentialRow(
            String domainId,
            String userId,
            Map<String, Boolean> ensuredOwners,
            List<StagedCredential> stagedCredentials) {
        String key = ownerKey(domainId, userId);
        if (!ensuredOwners.containsKey(key)) {
            ensuredOwners.put(key, false);
            stagedCredentials.add(new StagedCredential(domainId, userId, null, false));
        }
    }

    private void createPlatformCredentialTable() {
        engineDb.execute("""
                CREATE TABLE IF NOT EXISTS platform_task_credential (
                    domain_id text NOT NULL,
                    creator_id text NOT NULL,
                    sealed_key text,
                    valid boolean NOT NULL,
                    PRIMARY KEY (domain_id, creator_id)
                )
                """);
    }

    private void createStagingTaskTables() {
        engineDb.execute("""
                CREATE TABLE IF NOT EXISTS platform_task (
                    id uuid PRIMARY KEY,
                    domain_id text NOT NULL,
                    creator_id text NOT NULL,
                    app_id text NOT NULL,
                    title text NOT NULL,
                    content jsonb NOT NULL,
                    form_revision text NOT NULL,
                    summary jsonb NOT NULL,
                    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
                    frequency jsonb NOT NULL,
                    time_zone text NOT NULL,
                    enabled boolean NOT NULL DEFAULT true,
                    pause_code text,
                    pause_message text,
                    next_run_at timestamp with time zone,
                    notify_email text,
                    locale text NOT NULL,
                    created_at timestamp with time zone NOT NULL DEFAULT now(),
                    updated_at timestamp with time zone NOT NULL DEFAULT now(),
                    CHECK (char_length(title) BETWEEN 1 AND 200),
                    CHECK (enabled OR (pause_code IS NULL AND next_run_at IS NULL)),
                    CHECK (pause_code IS NULL OR next_run_at IS NULL)
                )
                """);
        engineDb.execute("""
                CREATE TABLE IF NOT EXISTS platform_task_run (
                    id uuid PRIMARY KEY,
                    task_id uuid NOT NULL REFERENCES platform_task(id) ON DELETE CASCADE,
                    definition_snapshot jsonb NOT NULL,
                    trigger text NOT NULL,
                    status text NOT NULL DEFAULT 'running',
                    scheduled_at timestamp with time zone,
                    dispatched_at timestamp with time zone,
                    deadline timestamp with time zone,
                    started_at timestamp with time zone NOT NULL DEFAULT now(),
                    finished_at timestamp with time zone,
                    handle jsonb,
                    result_link jsonb,
                    result_summary text,
                    execution_details jsonb,
                    result text,
                    error_code text,
                    error_message text,
                    spend_time bigint,
                    CHECK (status IN ('running', 'completed', 'failed', 'skipped'))
                )
                """);
    }

    static boolean tableExists(JdbcTemplate db, String tableName) {
        Integer count = db.queryForObject("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema = CURRENT_SCHEMA() AND LOWER(table_name) = LOWER(?)
                """, Integer.class, tableName);
        return count != null && count > 0;
    }

    private static long countRows(JdbcTemplate db, String tableName) {
        Long count = db.queryForObject("SELECT COUNT(*) FROM " + tableName, Long.class);
        return count == null ? 0L : count;
    }

    private static Map<String, Long> domainCounts(JdbcTemplate db, String sql) {
        return db.query(sql, rs -> {
            Map<String, Long> counts = new LinkedHashMap<>();
            while (rs.next()) {
                counts.put(rs.getString(1), rs.getLong(2));
            }
            return counts;
        });
    }

    private static DataSource workbenchDataSource() {
        String pg = "jdbc:postgresql://" + env("POSTGRES_HOST", "postgres")
                + ":" + env("POSTGRES_PORT", "5432") + "/";
        var ds = new DriverManagerDataSource(
                pg + env("POSTGRES_DB", "ontoplato"), env("POSTGRES_USER", ""), env("POSTGRES_PASSWORD", ""));
        String explicit = env("DATABASE_URL", env("PG_CONNECTION_STRING", ""));
        if (!explicit.isEmpty()) {
            URI uri = parseWorkbenchUri(explicit);
            ds.setUrl("jdbc:postgresql://" + uri.getRawAuthority().substring(uri.getRawAuthority().lastIndexOf('@') + 1)
                    + uri.getRawPath() + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery()));
            ds.setUsername(null);
            ds.setPassword(null);
            if (uri.getRawUserInfo() != null) {
                String[] parts = uri.getRawUserInfo().split(":", 2);
                ds.setUsername(URLDecoder.decode(parts[0].replace("+", "%2B"), StandardCharsets.UTF_8));
                if (parts.length == 2) {
                    ds.setPassword(URLDecoder.decode(parts[1].replace("+", "%2B"), StandardCharsets.UTF_8));
                }
            }
        }
        ds.setSchema(env("PG_SCHEMA", "public"));
        return ds;
    }

    private static URI parseWorkbenchUri(String value) {
        try {
            URI uri = new URI(value);
            if (("postgres".equals(uri.getScheme()) || "postgresql".equals(uri.getScheme()))
                    && uri.getRawAuthority() != null && uri.getRawFragment() == null) {
                return uri;
            }
        } catch (URISyntaxException malformed) {
            throw new IllegalArgumentException("Malformed Workbench database URL");
        }
        throw new IllegalArgumentException("Workbench database URL must be PostgreSQL");
    }

    private static String env(String key, String fallback) {
        String value = System.getenv(key);
        return value == null || value.isBlank() ? fallback : value;
    }

    private static String ownerKey(String domainId, String userId) {
        return domainId + "\0" + userId;
    }

    private static String textVal(Map<String, Object> row, String key) {
        Object value = row.get(key);
        return value == null ? null : value.toString();
    }

    private static boolean boolVal(Object value) {
        if (value instanceof Boolean b) {
            return b;
        }
        if (value instanceof Number n) {
            return n.intValue() != 0;
        }
        return value != null && Boolean.parseBoolean(value.toString());
    }

    private static boolean intEquals(Object value, int expected) {
        return value instanceof Number n && n.intValue() == expected;
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private static String blankFallback(String value, String fallback) {
        return isBlank(value) ? fallback : value.trim();
    }

    private static String firstNonBlankLine(String text) {
        return text.lines().map(String::trim).filter(line -> !line.isEmpty()).findFirst().orElse("");
    }

    private static String truncate(String text, int max) {
        return text.length() <= max ? text : text.substring(0, max);
    }

    private static Timestamp millisOrFallback(Object value, Instant fallback) {
        if (value instanceof Number number) {
            return Timestamp.from(Instant.ofEpochMilli(number.longValue()));
        }
        return Timestamp.from(fallback);
    }

    private record AgentRow(String id, String domainId, String name, boolean enabled) {}

    private record CredentialEval(String sealedKey, boolean valid, String outcome, String reason) {}

    private record StagedCredential(String domainId, String creatorId, String sealedKey, boolean valid) {}

    private record StagedTask(
            UUID id, String domainId, String creatorId, String appId, String title,
            String contentJson, String formRevision, String summaryJson, long revision,
            String frequencyJson, String timeZone, boolean enabled, String pauseCode,
            String pauseMessage, Timestamp nextRunAt, String notifyEmail, String locale,
            Timestamp createdAt, Timestamp updatedAt) {}

    private record StagedWriteTaskRef(
            UUID taskId, String domainId, String creatorId, String functionId, String title,
            JsonNode frequency, JsonNode summary, String timeZone, String locale) {}

    private record StagedRun(
            UUID id, UUID taskId, String domainId, String definitionSnapshotJson, String trigger,
            String status, Timestamp startedAt, Timestamp finishedAt, String resultLinkJson,
            String executionDetailsJson, String result, String errorCode, String errorMessage,
            Long spendTime) {}

    public record StageRequest(
            Map<String, Map<String, String>> agentMap,
            String nodeTimeZone,
            String javaTimeZone,
            String serviceId,
            String locale) {}

    public record DomainPolicyCheck(String domainId, String policyId, boolean present) {}

    public record CredentialOutcome(String domainId, String userId, String outcome, boolean valid, String reason) {}

    public record RuleOutcome(
            String domainId, String sourceId, String targetId, String outcome, String pauseCode, String reason) {
        static RuleOutcome skipped(String domainId, String sourceId, String reason) {
            return new RuleOutcome(domainId, sourceId, null, "skipped", null, reason);
        }
    }

    public record WriteTaskOutcome(
            String domainId, String sourceId, String targetId, String functionId, String actionId,
            String executorId, String sourceStatus, String outcome, String pauseCode, String reason) {
        static WriteTaskOutcome skipped(
                String domainId, String sourceId, String functionId, String sourceStatus,
                List<String> candidateActions, String reason) {
            return new WriteTaskOutcome(domainId, sourceId, null, functionId, null, null, sourceStatus, "skipped", null, reason);
        }
    }

    public record WriteTaskResultOutcome(
            String domainId, String sourceId, String sourceTaskId, String targetId, String outcome, String reason) {}

    public record PausedWriteTaskNotice(
            String domainId,
            String sourceId,
            String triggerId,
            String title,
            String cron,
            String timeZone,
            String actionId,
            String executorId,
            String reason,
            String recoveryHint) {}

    public record DescriptionUpdate(String triggerId, String description) {}

    public record RetiredTableSummary(String side, String table, boolean existed, long sourceRows) {}

    public record StageResult(
            boolean blocked,
            List<String> blockers,
            List<DomainPolicyCheck> defaultPolicies,
            List<CredentialOutcome> credentials,
            List<RuleOutcome> rules,
            List<WriteTaskOutcome> writeTasks,
            List<WriteTaskResultOutcome> writeTaskResults,
            List<PausedWriteTaskNotice> pausedWriteTasks,
            List<DescriptionUpdate> descriptionUpdates,
            List<RetiredTableSummary> retiredTables,
            Map<String, Long> expectedDefinitionsByDomain,
            Map<String, Long> expectedRunsByDomain,
            Map<String, Long> expectedCredentialsByDomain) {
        static StageResult blockedResult(List<String> blockers, List<DomainPolicyCheck> policyChecks) {
            return new StageResult(true, blockers, policyChecks, List.of(), List.of(), List.of(), List.of(),
                    List.of(), List.of(), List.of(), Map.of(), Map.of(), Map.of());
        }
    }

    public record DescriptionRequest(List<DescriptionUpdate> updates) {}

    public record DescriptionResult(int updated) {}

    public record VerifyRequest(
            Map<String, Long> expectedDefinitionsByDomain,
            Map<String, Long> expectedRunsByDomain,
            Map<String, Long> expectedCredentialsByDomain,
            List<DescriptionUpdate> descriptionUpdates) {}

    public record VerifyResult(
            boolean verified,
            Map<String, Long> definitionsByDomain,
            Map<String, Long> runsByDomain,
            Map<String, Long> credentialsByDomain,
            int descriptionsVerified) {}
}
