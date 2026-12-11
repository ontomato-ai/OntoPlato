package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.BuiltinDetailEntries;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.migration.OfflineDataEngineMigration;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.context.ApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

/** Applies a planned 4.1.9 conversion only through the release upgrade command. */
public final class LegacyAuthorizationUpgrade {
    record Person(String userId, boolean active, boolean repairAdmin, boolean needsAdminReview,
                  List<String> roleIds, List<String> organizationGrantIds) {}
    record Target(String kind, String key, Verb verb, GrantScope scope, OwnerFacts ownerFacts) {
        boolean management() { return "MANAGEMENT".equals(kind); }

        ObjectTarget in(String domain) {
            return new ObjectTarget(domain, Kind.valueOf(kind), key);
        }

        Request request(String domain, OwnerFacts facts) {
            if (management()) return new Management(key);
            var target = in(domain);
            return switch (verb) {
                case ENTER -> new Entry(target);
                case CREATE -> new Create(target.kind());
                case EXECUTE -> new AuthorizationService.Action(target, new Standalone(),
                        ExecutionTarget.LIVE, facts);
                default -> new ObjectAccess(target, verb, facts);
            };
        }
    }
    record Candidate(String rule, Target target, List<String> postIds, boolean administratorGrant,
                     boolean memberGrant, Set<String> oldAudience, Set<String> expected,
                     Map<String, List<String>> oldAttribution) {}
    record DomainPlan(String domainId, String administratorRoleId, List<String> workbenchPresetIds, List<Person> people,
                      List<Candidate> candidates, List<Map<String, Object>> sourceDifferences) {}
    record Plan(List<DomainPlan> domains) {}
    record Result(String domainId, String userId, String rule, Target target, boolean oldAllowed,
                  boolean candidateAllowed, boolean targetAllowed, List<String> sourcePolicies,
                  List<String> roleIds, List<String> organizationGrantIds, String outcome, String reason,
                  String sourceBasis) {}

    /** Accepted widening report entry ("更改连带查看"). */
    public record ChangeImpliesReadEntry(
            String domainId,
            String policyId,
            String groupId,
            String grantedAccess,
            List<String> originalOperations,
            List<String> addedReadOperations,
            List<String> affectedRoleIds,
            int affectedUserCount) {}

    /** Accepted narrowing report entry ("需要重新配置的组"). */
    public record ReconfigurationRequiredEntry(
            String domainId,
            String policyId,
            String groupId,
            List<String> originalOperations,
            List<String> affectedRoleIds,
            int affectedUserCount,
            String note) {}

    /** Structured management function-group conversion report with the two required sections. */
    public record ManagementGroupReport(
            List<ChangeImpliesReadEntry> changeImpliesRead,
            List<ReconfigurationRequiredEntry> reconfigurationRequired) {
        public static final String RECONFIGURATION_NOTE = "需要管理员重新配置";

        public String toMarkdown() {
            var sb = new StringBuilder();
            sb.append("## 更改连带查看\n\n");
            if (changeImpliesRead.isEmpty()) {
                sb.append("无。\n\n");
            } else {
                sb.append("| 域 | 策略 | 功能组 | 授予档位 | 原操作 | 连带新增的查看操作 | 受影响角色 | 受影响人数 |\n");
                sb.append("| --- | --- | --- | --- | --- | --- | --- | --- |\n");
                for (var entry : changeImpliesRead) {
                    sb.append("| ").append(entry.domainId())
                            .append(" | ").append(entry.policyId())
                            .append(" | ").append(entry.groupId())
                            .append(" | ").append(entry.grantedAccess())
                            .append(" | ").append(String.join(", ", entry.originalOperations()))
                            .append(" | ").append(String.join(", ", entry.addedReadOperations()))
                            .append(" | ").append(String.join(", ", entry.affectedRoleIds()))
                            .append(" | ").append(entry.affectedUserCount())
                            .append(" |\n");
                }
                sb.append('\n');
            }
            sb.append("## 需要重新配置的组\n\n");
            if (reconfigurationRequired.isEmpty()) {
                sb.append("无。\n");
            } else {
                sb.append("| 域 | 策略 | 功能组 | 原操作 | 受影响角色 | 受影响人数 | 说明 |\n");
                sb.append("| --- | --- | --- | --- | --- | --- | --- |\n");
                for (var entry : reconfigurationRequired) {
                    sb.append("| ").append(entry.domainId())
                            .append(" | ").append(entry.policyId())
                            .append(" | ").append(entry.groupId())
                            .append(" | ").append(String.join(", ", entry.originalOperations()))
                            .append(" | ").append(String.join(", ", entry.affectedRoleIds()))
                            .append(" | ").append(entry.affectedUserCount())
                            .append(" | ").append(entry.note())
                            .append(" |\n");
                }
            }
            return sb.toString();
        }
    }

    record PolicyConversion(
            String policyId,
            ManagementOperations.LegacyGroupConversion conversion) {}

    record ManagementGroupConversion(
            Map<String, Map<String, ManagementOperations.Access>> grantsByPolicy,
            List<PolicyConversion> policyConversions) {
        Set<String> reconfigurationPoliciesForOperation(String operationId) {
            var result = new TreeSet<String>();
            for (var item : policyConversions) {
                for (var req : item.conversion().reconfigurationRequired()) {
                    if (req.originalOperations().contains(operationId)) {
                        result.add(item.policyId());
                    }
                }
            }
            return Set.copyOf(result);
        }

        boolean hasAddedReadOperation(String operationId) {
            for (var item : policyConversions) {
                for (var entry : item.conversion().changeImpliesRead()) {
                    if (entry.addedReadOperations().contains(operationId)) {
                        return true;
                    }
                }
            }
            return false;
        }
    }

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final SysPostDao posts;
    private final PostSvc postSvc;
    private final SysRolePostRltDao links;
    private final SysRoleUserRltDao assignments;
    private final JdbcAuthorizationStore store;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final ManagementOperations operations;
    private final PresetAgentPolicies presets;
    private final ActionDao actions;
    private final ApplicationEntryPolicies entries;

    LegacyAuthorizationUpgrade(JdbcTemplate jdbc, TransactionTemplate transactions, SysPostDao posts,
                               PostSvc postSvc, SysRolePostRltDao links, SysRoleUserRltDao assignments,
                               JdbcAuthorizationStore store, AuthorizationService authorization,
                               AuthorizationPolicies policies, ManagementOperations operations,
                               PresetAgentPolicies presets, ActionDao actions, ApplicationEntryPolicies entries) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.posts = posts;
        this.postSvc = postSvc;
        this.links = links;
        this.assignments = assignments;
        this.store = store;
        this.authorization = authorization;
        this.policies = policies;
        this.operations = operations;
        this.presets = presets;
        this.actions = actions;
        this.entries = entries;
    }

    private static LegacyAuthorizationUpgrade assemble(ApplicationContext context) {
        return new LegacyAuthorizationUpgrade(context.getBean(JdbcTemplate.class),
                context.getBean(TransactionTemplate.class), context.getBean(SysPostDao.class),
                context.getBean(PostSvc.class), context.getBean(SysRolePostRltDao.class),
                context.getBean(SysRoleUserRltDao.class), context.getBean(JdbcAuthorizationStore.class),
                context.getBean(AuthorizationService.class), context.getBean(AuthorizationPolicies.class),
                context.getBean(ManagementOperations.class), context.getBean(PresetAgentPolicies.class),
                context.getBean(ActionDao.class), context.getBean(ApplicationEntryPolicies.class));
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 2 && "prepare-trigger-create".equals(args[1])) {
            try (var context = OfflineDataEngineMigration.offlineContext(args[0])) {
                context.refresh();
                prepareTriggerCreate(context.getBean(JdbcTemplate.class), context.getBean(TransactionTemplate.class),
                        context.getBean(JdbcAuthorizationStore.class));
            }
            return;
        }
        if (args.length != 3)
            throw new IllegalArgumentException("Expected <application-class> (prepare-trigger-create | contract <output>"
                    + " | <permission-plan.json> <permission-results.jsonl>)");
        var mapper = new ObjectMapper();
        if ("contract".equals(args[1])) {
            writeContract(mapper, Path.of(args[2]));
            return;
        }
        var plan = mapper.readValue(Path.of(args[1]).toFile(), Plan.class);
        Path resultsPath = Path.of(args[2]);
        ManagementGroupReport report;
        try (var context = OfflineDataEngineMigration.offlineContext(args[0]);
             var output = Files.newBufferedWriter(resultsPath, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
            context.refresh();
            report = assemble(context).run(plan, mapper, output);
        }
        writeManagementGroupReportFiles(resultsPath, report, mapper);
    }

    static void writeManagementGroupReportFiles(Path resultsPath, ManagementGroupReport report, ObjectMapper mapper)
            throws IOException {
        String name = resultsPath.getFileName().toString();
        String stem = name.endsWith(".jsonl") ? name.substring(0, name.length() - ".jsonl".length()) : name;
        Path parent = resultsPath.getParent();
        Path jsonPath = parent == null
                ? Path.of(stem + ".management-groups.json")
                : parent.resolve(stem + ".management-groups.json");
        Path mdPath = parent == null
                ? Path.of(stem + ".management-groups.md")
                : parent.resolve(stem + ".management-groups.md");
        mapper.writerWithDefaultPrettyPrinter().writeValue(jsonPath.toFile(), report);
        Files.writeString(mdPath, report.toMarkdown(), StandardCharsets.UTF_8);
    }

    static void prepareTriggerCreate(JdbcTemplate jdbc, TransactionTemplate transactions, JdbcAuthorizationStore store) {
        transactions.executeWithoutResult(transaction -> {
            for (String domain : jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class)) {
                ApplicationEntryPolicies.grantMemberCreates(store, domain);
            }
        });
    }

    static void writeContract(ObjectMapper mapper, Path output) throws IOException {
        try (var rules = LegacyAuthorizationUpgrade.class.getResourceAsStream("/authorization/v419-permission-mappings.json");
             var stream = Files.newOutputStream(output, StandardOpenOption.CREATE_NEW)) {
            var administratorCreateKinds = DomainDefaultObjectGrants.administratorCreateKinds().stream()
                    .map(Enum::name)
                    .collect(Collectors.toCollection(TreeSet::new));
            var memberCreateKinds = DomainDefaultObjectGrants.memberCreateKinds().stream()
                    .map(Enum::name)
                    .collect(Collectors.toCollection(TreeSet::new));
            mapper.writeValue(stream, Map.of(
                    "rules", mapper.readTree(rules),
                    "administratorEntries", new TreeSet<>(DomainDefaultObjectGrants.allBuiltinEntries()),
                    "memberEntries", new TreeSet<>(DomainDefaultObjectGrants.memberEntries()),
                    "detailEntries", new TreeSet<>(BuiltinDetailEntries.all()),
                    "administratorCreateKinds", administratorCreateKinds,
                    "memberCreateKinds", memberCreateKinds));
        }
    }

    /**
     * Converts per-operation management candidates into group-level grants using the shared non-widening rules owned by
     * {@link ManagementOperations#convertLegacyOperations(java.util.Collection)}.
     */
    static ManagementGroupConversion convertManagementCandidates(List<Candidate> candidates, ManagementOperations operations) {
        var requestedByPolicy = new TreeMap<String, Set<String>>();
        for (var candidate : candidates) {
            Target target = candidate.target();
            if (!target.management()) continue;
            var op = operations.require(target.key());
            for (String policyId : candidate.postIds()) {
                requestedByPolicy.computeIfAbsent(policyId, ignored -> new TreeSet<>()).add(op.id());
            }
        }
        var grantsByPolicy = new LinkedHashMap<String, Map<String, ManagementOperations.Access>>();
        var policyConversions = new ArrayList<PolicyConversion>();
        for (var policyEntry : requestedByPolicy.entrySet()) {
            String policyId = policyEntry.getKey();
            var converted = operations.convertLegacyOperations(policyEntry.getValue());
            if (!converted.grants().isEmpty()) {
                grantsByPolicy.put(policyId, converted.grants());
            }
            policyConversions.add(new PolicyConversion(policyId, converted));
        }
        return new ManagementGroupConversion(grantsByPolicy, List.copyOf(policyConversions));
    }

    ManagementGroupReport run(Plan plan, ObjectMapper mapper, BufferedWriter output) {
        var changeImpliesRead = new ArrayList<ChangeImpliesReadEntry>();
        var reconfigurationRequired = new ArrayList<ReconfigurationRequiredEntry>();
        transactions.executeWithoutResult(transaction -> {
            for (var domain : plan.domains()) {
                var dataBefore = dataPermissions(domain, mapper);
                var conversion = apply(domain);
                var results = verify(domain, conversion);
                for (var result : results) {
                    writeResult(mapper, output, result);
                    if ("candidate-mismatch".equals(result.outcome())) {
                        throw new IllegalStateException("Authorization differs from the candidate for "
                                + result.domainId() + "/" + result.userId() + " " + result.target());
                    }
                }
                collectDomainReport(domain, conversion, results, changeImpliesRead, reconfigurationRequired);
                verifyData(domain, dataBefore, mapper, output);
            }
        });
        return new ManagementGroupReport(List.copyOf(changeImpliesRead), List.copyOf(reconfigurationRequired));
    }

    private void collectDomainReport(
            DomainPlan plan,
            ManagementGroupConversion conversion,
            List<Result> results,
            List<ChangeImpliesReadEntry> changeImpliesReadOut,
            List<ReconfigurationRequiredEntry> reconfigurationRequiredOut) {
        String domain = plan.domainId();
        Map<String, Person> activePeople = plan.people().stream()
                .filter(Person::active)
                .collect(Collectors.toMap(Person::userId, person -> person));
        for (var policyConversion : conversion.policyConversions()) {
            String policyId = policyConversion.policyId();
            var boundRoles = boundRolesForManagementPolicy(domain, policyId);
            for (var item : policyConversion.conversion().changeImpliesRead()) {
                var affectedUsers = attributedActiveUsers(plan.candidates(), activePeople, policyId, item.originalOperations());
                var roles = boundRoles != null ? boundRoles : rolesOfUsers(activePeople, affectedUsers);
                changeImpliesReadOut.add(new ChangeImpliesReadEntry(
                        domain,
                        policyId,
                        item.groupId(),
                        ManagementOperations.Access.CHANGE.name(),
                        item.originalOperations().stream().sorted().toList(),
                        item.addedReadOperations().stream().sorted().toList(),
                        roles,
                        affectedUsers.size()));
            }
            for (var item : policyConversion.conversion().reconfigurationRequired()) {
                var affectedUsers = new TreeSet<String>();
                for (var result : results) {
                    if ("reconfiguration-required".equals(result.outcome())
                            && item.originalOperations().contains(result.target().key())
                            && (result.sourcePolicies().contains(policyId)
                                    || (result.sourcePolicies().isEmpty()
                                            && attributedActiveUsers(plan.candidates(), activePeople, policyId, item.originalOperations())
                                                    .contains(result.userId())))) {
                        affectedUsers.add(result.userId());
                    }
                }
                if (affectedUsers.isEmpty()) {
                    affectedUsers.addAll(attributedActiveUsers(plan.candidates(), activePeople, policyId, item.originalOperations()));
                }
                var roles = boundRoles != null ? boundRoles : rolesOfUsers(activePeople, affectedUsers);
                reconfigurationRequiredOut.add(new ReconfigurationRequiredEntry(
                        domain,
                        policyId,
                        item.groupId(),
                        item.originalOperations().stream().sorted().toList(),
                        roles,
                        affectedUsers.size(),
                        ManagementGroupReport.RECONFIGURATION_NOTE));
            }
        }
    }

    private List<String> boundRolesForManagementPolicy(String domain, String policyId) {
        if (jdbc == null) return null;
        return jdbc.queryForList("""
                SELECT DISTINCT rp.role_id FROM sys_role_post_rlt rp JOIN sys_role r ON r.id=rp.role_id
                WHERE rp.post_id=? AND rp.post_type=? AND r.domain_id=? ORDER BY rp.role_id
                """, String.class, policyId, PolicyTypes.MANAGEMENT, domain);
    }

    private static Set<String> attributedActiveUsers(
            List<Candidate> candidates,
            Map<String, Person> activePeople,
            String policyId,
            Set<String> operations) {
        var users = new TreeSet<String>();
        for (var candidate : candidates) {
            if (!candidate.target().management() || !operations.contains(candidate.target().key())) continue;
            for (var entry : candidate.oldAttribution().entrySet()) {
                if (activePeople.containsKey(entry.getKey()) && entry.getValue().contains(policyId)) {
                    users.add(entry.getKey());
                }
            }
        }
        return users;
    }

    private static List<String> rolesOfUsers(Map<String, Person> activePeople, Set<String> userIds) {
        var roles = new TreeSet<String>();
        for (String userId : userIds) {
            Person person = activePeople.get(userId);
            if (person != null) roles.addAll(person.roleIds());
        }
        return List.copyOf(roles);
    }

    private Map<String, JsonNode> dataPermissions(DomainPlan plan, ObjectMapper mapper) {
        var result = new HashMap<String, JsonNode>();
        for (var person : plan.people()) {
            if (person.active()) {
                var subject = authorization.resolveSubject(new VerifiedIdentity(
                        plan.domainId(), person.userId(), CredentialLimit.UNRESTRICTED));
                result.put(person.userId(), mapper.valueToTree(authorization.resolveData(subject, new Data(List.of()))));
            }
        }
        return result;
    }

    private void verifyData(DomainPlan plan, Map<String, JsonNode> before, ObjectMapper mapper, BufferedWriter output) {
        var after = dataPermissions(plan, mapper);
        for (var person : plan.people()) {
            if (!person.active()) continue;
            boolean changed = !Objects.equals(before.get(person.userId()), after.get(person.userId()));
            String outcome = changed ? person.repairAdmin() ? "changed" : "candidate-mismatch" : "matched";
            String reason = changed ? person.repairAdmin() ? "administrator-binding-repair-data-change"
                    : "data-permission-changed-during-policy-conversion" : "retained-data-permission";
            writeResult(mapper, output, new Result(plan.domainId(), person.userId(), "retain-data-policy",
                    new Target("DATA", "row-column-rules", null, null, null), false, false, false, List.of(),
                    person.roleIds(), person.organizationGrantIds(), outcome, reason, "target-formal-before-and-after"));
            if (changed && !person.repairAdmin())
                throw new IllegalStateException("Data permission changed for " + plan.domainId() + "/" + person.userId());
        }
    }

    private static void writeResult(ObjectMapper mapper, BufferedWriter output, Result result) {
        try {
            output.write(mapper.writeValueAsString(result));
            output.newLine();
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    private ManagementGroupConversion apply(DomainPlan plan) {
        String domain = plan.domainId();
        String adminRole = plan.administratorRoleId();
        String memberPolicy = store.domainPolicy(domain).policyId();
        for (var person : plan.people()) {
            if (person.repairAdmin()) {
                String id = stableId("member-admin", domain, person.userId(), adminRole);
                if (assignments.getById(id) == null)
                    assignments.insertStoredRow(SysRoleUserRlt.builder().id(id).userId(person.userId())
                            .roleId(adminRole).createTime(new Date()).build());
            }
        }

        entries.initializeDomainMemberDefaults(domain);
        var conversion = convertManagementCandidates(plan.candidates(), operations);
        for (var policyEntry : conversion.grantsByPolicy().entrySet()) {
            String policyId = policyEntry.getKey();
            for (var groupEntry : policyEntry.getValue().entrySet()) {
                policies.validateRestoredManagementGroup(
                        groupEntry.getKey(), groupEntry.getValue().name(), PolicyTypes.MANAGEMENT);
                store.grantManagementGroup(domain, policyId, groupEntry.getKey(), groupEntry.getValue());
            }
        }
        var objectPolicies = new HashMap<String, String>();
        for (var candidate : plan.candidates()) {
            Target target = candidate.target();
            if (target.management()) continue;
            for (String source : candidate.postIds()) {
                String policy = objectPolicies.computeIfAbsent(source, id -> deriveObjectPolicy(domain, id));
                grant(domain, policy, target);
            }
            if (candidate.administratorGrant()) {
                String policy = objectPolicies.computeIfAbsent("", ignored -> administratorPolicy(domain, adminRole));
                grant(domain, policy, target);
            }
            if (candidate.memberGrant()) grant(domain, memberPolicy, target);
        }
        presets.initialize(domain, List.of(OntologyAgentStore.RETRIEVER));
        if (!plan.workbenchPresetIds().isEmpty()) presets.initialize(domain, plan.workbenchPresetIds());
        return conversion;
    }

    private void grant(String domain, String policy, Target target) {
        var grant = new ObjectGrant(policy, target.in(domain), target.verb(), target.scope());
        policies.validateRestoredObjectGrant(grant, PolicyTypes.OBJECT);
        policies.validateRestoredObjectTarget(grant);
        store.grantObject(grant);
    }

    private String deriveObjectPolicy(String domain, String sourceId) {
        var source = posts.getById(sourceId);
        if (source == null || !domain.equals(source.getDomainId()) || !Objects.equals(source.getPostType(), PolicyTypes.MANAGEMENT))
            throw new IllegalStateException("Missing source policy " + domain + "/" + sourceId);
        var roles = jdbc.queryForList("""
                SELECT DISTINCT rp.role_id FROM sys_role_post_rlt rp JOIN sys_role r ON r.id=rp.role_id
                WHERE rp.post_id=? AND rp.post_type=? AND r.domain_id=? ORDER BY rp.role_id
                """, String.class, sourceId, PolicyTypes.MANAGEMENT, domain);
        return objectPolicy(domain, stableId("object-policy", domain, sourceId),
                source.getPostName() + "（对象）", source.getParentId(), roles);
    }

    private String administratorPolicy(String domain, String adminRole) {
        return objectPolicy(domain, stableId("administrator-policy", domain, adminRole),
                "升级保留的域管理员对象权限", SystemUtils.ROOT_PARENT_ID, List.of(adminRole));
    }

    private String objectPolicy(String domain, String id, String label, String parent, List<String> roles) {
        var existing = posts.getById(id);
        if (existing == null) {
            var post = new SysPost();
            post.setId(id);
            post.setDomainId(domain);
            post.setParentId(parent);
            post.setPostName(label);
            post.setPostType(PolicyTypes.OBJECT);
            post.setFullData(0);
            postSvc.createPresetPolicy(post);
        } else {
            store.requireObjectPolicy(domain, id);
        }
        for (var role : roles) {
            String linkId = stableId("object-policy-link", domain, id, role);
            if (links.getById(linkId) == null)
                links.insertStoredRow(SysRolePostRlt.builder().id(linkId).postId(id).postType(PolicyTypes.OBJECT)
                        .roleId(role).createTime(new Date()).build());
        }
        return id;
    }

    static String stableId(String... parts) {
        return UUID.nameUUIDFromBytes(String.join("\0", parts).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private OwnerFacts ownerFacts(String domain, Target target) {
        if (!"ACTION".equals(target.kind()) || target.verb() == Verb.CREATE) return target.ownerFacts();
        var row = actions.queryById(target.key());
        if (row == null || !(row[0] instanceof Action action) || !domain.equals(action.getDomainId()))
            throw new IllegalStateException("Missing action to verify " + domain + "/" + target.key());
        return ActionAuthorization.ownership(action);
    }

    private List<Result> verify(DomainPlan plan, ManagementGroupConversion conversion) {
        String domain = plan.domainId();
        var results = new ArrayList<Result>();
        var subjects = plan.people().stream().filter(Person::active)
                .collect(Collectors.toMap(Person::userId, person -> authorization.resolveSubject(
                        new VerifiedIdentity(domain, person.userId(), CredentialLimit.UNRESTRICTED))));
        for (var candidate : plan.candidates()) {
            var target = candidate.target();
            Request request = target.request(domain, ownerFacts(domain, target));
            for (var person : plan.people()) {
                String user = person.userId();
                boolean before = candidate.oldAudience().contains(user);
                boolean expected = candidate.expected().contains(user);
                var subject = subjects.get(user);
                boolean actual = false;
                boolean scopeDiffers = false;
                if (subject != null && request instanceof AuthorizationService.Action action) {
                    var decision = authorization.decideAction(subject, action);
                    actual = decision.decision().allowed();
                    scopeDiffers = actual && GrantScope.ALL.equals(target.scope()) && !decision.admission().unrestricted();
                } else if (subject != null) {
                    actual = authorization.decide(subject, request).allowed();
                }
                boolean mismatch = actual != expected || scopeDiffers;
                String outcome;
                String reason;
                if (mismatch) {
                    var attributedPolicies = candidate.oldAttribution().getOrDefault(user, List.of());
                    var reconfigPolicies = target.management()
                            ? conversion.reconfigurationPoliciesForOperation(target.key()) : Set.<String>of();
                    boolean explainedNarrowing = target.management() && !actual && expected
                            && !reconfigPolicies.isEmpty()
                            && (!attributedPolicies.isEmpty()
                                    ? reconfigPolicies.containsAll(attributedPolicies)
                                    : !candidate.postIds().isEmpty() && reconfigPolicies.containsAll(candidate.postIds()));
                    boolean explainedChangeImpliesRead = target.management() && actual && !expected
                            && conversion.hasAddedReadOperation(target.key());
                    if (explainedNarrowing) {
                        outcome = "reconfiguration-required";
                        reason = "reconfiguration-required:" + operations.require(target.key()).group();
                    } else if (explainedChangeImpliesRead) {
                        outcome = "change-implies-read";
                        reason = "change-implies-read:" + operations.require(target.key()).group();
                    } else {
                        outcome = "candidate-mismatch";
                        reason = "formal-decision-differs-from-candidate";
                    }
                } else {
                    outcome = before == actual ? "matched" : actual ? "added" : "missing";
                    reason = before == actual ? "equivalent" : candidate.rule();
                }
                results.add(new Result(domain, user, candidate.rule(), candidate.target(), before, expected, actual,
                        candidate.oldAttribution().getOrDefault(user, List.of()), person.roleIds(),
                        person.organizationGrantIds(), outcome, reason, "legacy-static-calculation"));
            }
        }
        return results;
    }
}
