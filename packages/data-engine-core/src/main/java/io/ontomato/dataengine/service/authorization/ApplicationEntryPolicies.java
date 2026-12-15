package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.productstorage.BuiltinProductCatalog;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageStore;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

/** Writes entry policies for targets validated and locked by the application catalog. */
@Slf4j
@Service
public class ApplicationEntryPolicies {
    static final String BASELINE_TABLE = "builtin_entry_dependency_baseline";
    static final String PLATFORM_COMPONENT_DEFAULT_BASELINE_KEY = "__platform_component_default__";
    public static final long PLATFORM_COMPONENT_LOCK_KEY = 0x6275696c74696eL;
    private static final long RECONCILE_LOCK_KEY = PLATFORM_COMPONENT_LOCK_KEY;

    public record EntryGrantResult(int addedGrants, List<SavePermissionReconfiguration.MissingTarget> missingTargets) {}

    record DependencyKey(String objectType, String objectKey, String verb) {}

    private final DomainMemberPolicy members;
    private final JdbcAuthorizationStore store;
    private final PostSvc policies;
    private final SysRolePostRltDao rolePolicies;
    private final GovernedEntryDependencies dependencies;
    private final PresetAgentInitializer presetAgents;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final BuiltinProductCatalog builtinProducts;
    private final PlatformComponentPackageStore platformPackages;

    @Autowired
    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents, JdbcTemplate jdbc, TransactionTemplate transactions,
            @Lazy BuiltinProductCatalog builtinProducts, PlatformComponentPackageStore platformPackages) {
        this.members = members;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
        this.dependencies = dependencies;
        this.presetAgents = presetAgents;
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.builtinProducts = builtinProducts;
        this.platformPackages = platformPackages;
    }

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents, JdbcTemplate jdbc, TransactionTemplate transactions) {
        this(members, store, policies, rolePolicies, dependencies, presetAgents, jdbc, transactions, null, null);
    }

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents) {
        this(members, store, policies, rolePolicies, dependencies, presetAgents, null, null, null, null);
    }

    public static boolean isBuiltinDependency(GovernedEntryDependencies.Dependency dependency) {
        return dependency.presetKind() != null
                || AuthorizationPolicies.builtinProduct(Kind.valueOf(dependency.objectType()), dependency.objectKey());
    }

    static DependencyKey canonicalKey(GovernedEntryDependencies.Dependency dependency) {
        String key = dependency.presetKind() != null
                ? "preset:" + dependency.presetKind()
                : dependency.objectKey();
        return new DependencyKey(dependency.objectType(), key, dependency.verb());
    }

    @Transactional
    public void initializeDomain(String domainId, String userRoleId, String adminRoleId) {
        String userPolicy = createRolePolicy(domainId, userRoleId, "User");
        String administratorPolicy = createRolePolicy(domainId, adminRoleId, "Administrator");
        grantUserReadManagementOperations(domainId, userRoleId, DomainDefaultObjectGrants.userManagementOperations());
        presetAgents.initializeDomain(domainId);
        initializeDomainMemberDefaults(domainId);
        grantEntries(domainId, userPolicy, DomainDefaultObjectGrants.userEntries());
        grantEntries(domainId, administratorPolicy, DomainDefaultObjectGrants.administratorRoleEntries());
    }

    /** Creates the default read-only management policy for the regular user role and grants the given operations. */
    public String grantUserReadManagementOperations(String domainId, String userRoleId, Set<String> operations) {
        if (operations == null || operations.isEmpty()) return null;
        String policyId = createRoleManagementPolicy(domainId, userRoleId, "User");
        for (String operation : operations) {
            store.grantManagementOperation(domainId, policyId, operation);
        }
        return policyId;
    }

    List<SavePermissionReconfiguration.MissingTarget> initializeDomainMemberDefaults(String domainId) {
        String policyId = members.require(domainId).policyId();
        grantMemberManagementDefaults(domainId);
        grantDefaultPlatformComponents(domainId);
        return grantEntries(domainId, policyId, DomainDefaultObjectGrants.memberEntries()).missingTargets();
    }

    /**
     * Single default grant rule for platform components: every official SDK component and every
     * registered platform shared package member receives {@code COMPONENT/USE} in the domain's
     * reserved {@code domain_member_default} ("Everyone in the domain") policy.
     */
    public int grantDefaultPlatformComponents(String domainId) {
        if (jdbc != null) {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + RECONCILE_LOCK_KEY + ")");
        }
        return grantDefaultPlatformComponents(domainId, currentPlatformComponentIds());
    }

    /** Grants the given platform component IDs to one domain's {@code domain_member_default} policy. */
    public int grantDefaultPlatformComponents(String domainId, Collection<String> componentIds) {
        if (componentIds == null || componentIds.isEmpty()) return 0;
        String policyId = members.require(domainId).policyId();
        var policy = Set.of(policyId);
        var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(Kind.COMPONENT, Verb.USE);
        int added = 0;
        for (String componentId : componentIds) {
            var target = new ObjectTarget(domainId, Kind.COMPONENT, componentId);
            if (!store.objectGrantsForVerbs(target, satisfying, policy).isEmpty()) continue;
            store.grantObject(new ObjectGrant(policyId, target, Verb.USE, null));
            added++;
        }
        return added;
    }

    /** Locks all existing domain rows in stable order before mutating cross-domain grants. */
    public List<String> lockAllDomains() {
        if (jdbc == null) return List.of();
        return jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id FOR KEY SHARE", String.class);
    }

    /** Grants newly introduced platform component IDs to every domain's {@code domain_member_default} policy. */
    public int grantDefaultPlatformComponentsToAllDomains(Collection<String> componentIds) {
        if (componentIds == null || componentIds.isEmpty() || jdbc == null) return 0;
        return grantDefaultPlatformComponentsToDomains(lockAllDomains(), componentIds);
    }

    /** Grants newly introduced platform component IDs to the given locked domains' {@code domain_member_default} policy. */
    public int grantDefaultPlatformComponentsToDomains(Collection<String> domainIds, Collection<String> componentIds) {
        if (domainIds == null || domainIds.isEmpty() || componentIds == null || componentIds.isEmpty()) return 0;
        int added = 0;
        for (String domainId : domainIds) {
            added += grantDefaultPlatformComponents(domainId, componentIds);
        }
        return added;
    }

    private List<String> currentPlatformComponentIds() {
        var ids = new LinkedHashSet<String>();
        if (builtinProducts != null) {
            for (var item : builtinProducts.list(ProductStorageTypes.Kind.COMPONENT)) {
                ids.add(item.id());
            }
        }
        if (platformPackages != null) {
            ids.addAll(platformPackages.listComponentIds());
        }
        return List.copyOf(ids);
    }

    void grantMemberManagementOperation(String domainId, String operation) {
        store.grantManagementOperation(domainId, members.requireManagement(domainId).policyId(), operation);
    }

    void grantMemberManagementDefaults(String domainId) {
        var policy = members.requireManagement(domainId);
        for (String operation : DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS) {
            store.grantManagementOperation(domainId, policy.policyId(), operation);
        }
    }

    void grantMemberEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) grantEntries(domainId, members.require(domainId).policyId(), targetKeys);
    }

    /**
     * Reconciles built-in entry dependencies after built-in application declarations are updated at startup.
     * Only newly introduced dependencies (relative to the persisted baseline) are backfilled to policies
     * holding {@code ENTRY/<entry>/ENTER}; removed dependencies are never revoked and manually revoked
     * dependencies that were already in the baseline are never re-added.
     */
    public List<SavePermissionReconfiguration.MissingTarget> reconcileBuiltinEntryDependencies() {
        if (jdbc == null || transactions == null || dependencies == null) return List.of();
        return transactions.execute(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + RECONCILE_LOCK_KEY + ")");
            jdbc.execute("""
                    CREATE TABLE IF NOT EXISTS builtin_entry_dependency_baseline (
                        entry_key VARCHAR(256) NOT NULL,
                        object_type VARCHAR(32) NOT NULL,
                        object_key VARCHAR(256) NOT NULL,
                        verb VARCHAR(32) NOT NULL,
                        PRIMARY KEY (entry_key, object_type, object_key, verb)
                    )
                    """);
            if (!Boolean.TRUE.equals(jdbc.queryForObject(
                    "SELECT to_regclass('object_policy_grant') IS NOT NULL", Boolean.class))) {
                return List.of();
            }

            var currentByEntry = new LinkedHashMap<String, Set<DependencyKey>>();
            for (var entry : dependencies.readBuiltinEntries()) {
                var deps = new LinkedHashSet<DependencyKey>();
                for (var dependency : entry.dependencies()) {
                    if (!dependency.missingTarget() && isBuiltinDependency(dependency)) {
                        deps.add(canonicalKey(dependency));
                    }
                }
                if (!deps.isEmpty()) {
                    currentByEntry.put(entry.entryKey(), deps);
                }
            }
            if (builtinProducts != null) {
                var sdkDeps = new LinkedHashSet<DependencyKey>();
                for (var item : builtinProducts.list(ProductStorageTypes.Kind.COMPONENT)) {
                    sdkDeps.add(new DependencyKey(Kind.COMPONENT.name(), item.id(), Verb.USE.name()));
                }
                if (!sdkDeps.isEmpty()) {
                    currentByEntry.put(PLATFORM_COMPONENT_DEFAULT_BASELINE_KEY, sdkDeps);
                }
            }

            var previousByEntry = new LinkedHashMap<String, Set<DependencyKey>>();
            jdbc.query(
                    "SELECT entry_key, object_type, object_key, verb FROM " + BASELINE_TABLE
                            + " ORDER BY entry_key, object_type, object_key, verb",
                    rs -> {
                        previousByEntry.computeIfAbsent(rs.getString("entry_key"), ignored -> new LinkedHashSet<>())
                                .add(new DependencyKey(
                                        rs.getString("object_type"),
                                        rs.getString("object_key"),
                                        rs.getString("verb")));
                    });

            var addedByEntry = new LinkedHashMap<String, Set<DependencyKey>>();
            for (var item : currentByEntry.entrySet()) {
                var previous = previousByEntry.getOrDefault(item.getKey(), Set.of());
                var added = new LinkedHashSet<DependencyKey>();
                for (var dep : item.getValue()) {
                    if (!previous.contains(dep)) added.add(dep);
                }
                if (!added.isEmpty()) {
                    addedByEntry.put(item.getKey(), added);
                }
            }

            var addedSdkDeps = addedByEntry.remove(PLATFORM_COMPONENT_DEFAULT_BASELINE_KEY);
            int addedDefaultSdkComponents = 0;
            if (addedSdkDeps != null && !addedSdkDeps.isEmpty()) {
                var addedSdkIds = addedSdkDeps.stream().map(DependencyKey::objectKey).toList();
                grantDefaultPlatformComponentsToAllDomains(addedSdkIds);
                addedDefaultSdkComponents = addedSdkIds.size();
            }

            var missing = new ArrayList<SavePermissionReconfiguration.MissingTarget>();
            if (!addedByEntry.isEmpty()) {
                var entryKeys = List.copyOf(addedByEntry.keySet());
                String placeholders = String.join(", ", Collections.nCopies(entryKeys.size(), "?"));
                var grantsByDomain = new LinkedHashMap<String, Map<String, Set<String>>>();
                jdbc.query(
                        "SELECT domain_id, policy_id, target_key FROM object_policy_grant"
                                + " WHERE target_kind = 'ENTRY' AND verb = 'ENTER'"
                                + " AND target_key IN (" + placeholders + ")"
                                + " ORDER BY domain_id, policy_id, target_key",
                        rs -> {
                            grantsByDomain
                                    .computeIfAbsent(rs.getString("domain_id"), ignored -> new LinkedHashMap<>())
                                    .computeIfAbsent(rs.getString("policy_id"), ignored -> new LinkedHashSet<>())
                                    .add(rs.getString("target_key"));
                        },
                        entryKeys.toArray());

                for (var domainEntry : grantsByDomain.entrySet()) {
                    String domainId = domainEntry.getKey();
                    var domainEntryKeys = new LinkedHashSet<String>();
                    domainEntry.getValue().values().forEach(domainEntryKeys::addAll);
                    var filteredByEntry = new LinkedHashMap<String, GovernedEntryDependencies.Entry>();
                    for (var compiled : dependencies.readRegistered(domainId, domainEntryKeys)) {
                        var added = addedByEntry.getOrDefault(compiled.entryKey(), Set.of());
                        if (added.isEmpty()) continue;
                        var filtered = compiled.dependencies().stream()
                                .filter(dep -> isBuiltinDependency(dep) && added.contains(canonicalKey(dep)))
                                .toList();
                        if (!filtered.isEmpty()) {
                            filteredByEntry.put(compiled.entryKey(), new GovernedEntryDependencies.Entry(
                                    compiled.entryKey(), compiled.roots(), filtered));
                        }
                    }
                    if (filteredByEntry.isEmpty()) continue;
                    for (var policyEntry : domainEntry.getValue().entrySet()) {
                        var required = new ArrayList<GovernedEntryDependencies.Entry>();
                        for (String entryKey : policyEntry.getValue()) {
                            var entry = filteredByEntry.get(entryKey);
                            if (entry != null) required.add(entry);
                        }
                        if (!required.isEmpty()) {
                            missing.addAll(grantEntryDependencies(domainId, policyEntry.getKey(), required));
                        }
                    }
                }
            }

            if (!currentByEntry.equals(previousByEntry)) {
                jdbc.update("DELETE FROM " + BASELINE_TABLE);
                var rows = new ArrayList<Object[]>();
                for (var item : currentByEntry.entrySet()) {
                    for (var dep : item.getValue()) {
                        rows.add(new Object[] { item.getKey(), dep.objectType(), dep.objectKey(), dep.verb() });
                    }
                }
                if (!rows.isEmpty()) {
                    jdbc.batchUpdate(
                            "INSERT INTO " + BASELINE_TABLE + " (entry_key, object_type, object_key, verb) VALUES (?, ?, ?, ?)",
                            rows);
                }
                log.info("Reconciled built-in entry dependency baseline: {} entries updated, {} entries with new dependencies, {} new default SDK components, {} missing targets",
                        currentByEntry.size(), addedByEntry.size(), addedDefaultSdkComponents, missing.size());
                if (!missing.isEmpty()) {
                    log.warn("Missing targets while backfilling built-in entry dependencies: {}", missing);
                }
            }
            return List.copyOf(missing);
        });
    }

    private String createRolePolicy(String domainId, String roleId, String roleName) {
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Application entries (" + roleName + ")");
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.createPresetPolicy(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.OBJECT).build());
        return policyId;
    }

    private String createRoleManagementPolicy(String domainId, String roleId, String roleName) {
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Application read operations (" + roleName + ")");
        policy.setPostType(PolicyTypes.MANAGEMENT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.createPresetPolicy(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.MANAGEMENT).build());
        return policyId;
    }

    /** Grants each entry and expands its dependencies through the single entry-dependency implementation. */
    public EntryGrantResult grantEntries(String domainId, String policyId, Set<String> targetKeys) {
        if (targetKeys.isEmpty()) return new EntryGrantResult(0, List.of());
        var policy = Set.of(policyId);
        int added = 0;
        for (String key : targetKeys) {
            var target = new ObjectTarget(domainId, Kind.ENTRY, key);
            if (!store.objectGrantsForVerbs(target, Set.of(Verb.ENTER), policy).isEmpty()) continue;
            store.grantObject(new ObjectGrant(policyId, target, Verb.ENTER, null));
            added++;
        }
        var deps = applyEntryDependencies(domainId, policyId, dependencies.readRegistered(domainId, targetKeys));
        return new EntryGrantResult(added + deps.addedGrants(), deps.missingTargets());
    }

    public List<SavePermissionReconfiguration.MissingTarget> grantEntryDependencies(String domainId, String policyId,
            List<GovernedEntryDependencies.Entry> entries) {
        return applyEntryDependencies(domainId, policyId, entries).missingTargets();
    }

    public List<SavePermissionReconfiguration.MissingTarget> grantEntryDependencies(
            String domainId, String policyId, Set<String> entryIds) {
        return entryIds.isEmpty() ? List.of()
                : grantEntryDependencies(domainId, policyId, dependencies.readRegistered(domainId, entryIds));
    }

    private EntryGrantResult applyEntryDependencies(String domainId, String policyId,
            List<GovernedEntryDependencies.Entry> entries) {
        var policy = Set.of(policyId);
        var missing = new java.util.ArrayList<SavePermissionReconfiguration.MissingTarget>();
        int added = 0;
        for (var entry : entries) {
            for (var dependency : entry.dependencies()) {
                var kind = Kind.valueOf(dependency.objectType());
                if (dependency.missingTarget()) {
                    missing.add(new SavePermissionReconfiguration.MissingTarget(
                            domainId, policyId, entry.entryKey(), kind, dependency.objectKey(), dependency.presetKind()));
                    continue;
                }
                var target = new ObjectTarget(domainId, kind, dependency.objectKey());
                var verb = Verb.valueOf(dependency.verb());
                var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), verb);
                if (!store.objectGrantsForVerbs(target, satisfying, policy).isEmpty()) continue;
                var grant = new ObjectGrant(policyId, target, verb, verb == Verb.EXECUTE ? GrantScope.ALL : null);
                store.grantObject(grant);
                added++;
            }
        }
        return new EntryGrantResult(added, List.copyOf(missing));
    }
}
