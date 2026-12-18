package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.productstorage.BuiltinProductCatalog;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageStore;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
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
    static final String BUILTIN_DOMAIN_ENTRY_DEFAULT_BASELINE_KEY = "__builtin_entry_default__:DOMAIN";
    static final String BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY = "__builtin_entry_default__:ADMIN";
    static final String BUILTIN_USER_ENTRY_DEFAULT_BASELINE_KEY = "__builtin_entry_default__:USER";
    private static final String MANAGEMENT_OBJECT_TYPE = "MANAGEMENT";
    private static final String MANAGEMENT_OPERATE_VERB = "OPERATE";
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
    private final DomainDefaultObjectGrants defaultGrants;

    @Autowired
    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents, JdbcTemplate jdbc, TransactionTemplate transactions,
            @Lazy BuiltinProductCatalog builtinProducts, PlatformComponentPackageStore platformPackages) {
        this(members, store, policies, rolePolicies, dependencies, presetAgents, jdbc, transactions,
                builtinProducts, platformPackages, DomainDefaultObjectGrants.shipped());
    }

    ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents, JdbcTemplate jdbc, TransactionTemplate transactions,
            BuiltinProductCatalog builtinProducts, PlatformComponentPackageStore platformPackages,
            DomainDefaultObjectGrants defaultGrants) {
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
        this.defaultGrants = Objects.requireNonNull(defaultGrants, "default grants must not be null");
    }

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents, JdbcTemplate jdbc, TransactionTemplate transactions) {
        this(members, store, policies, rolePolicies, dependencies, presetAgents, jdbc, transactions,
                null, null, DomainDefaultObjectGrants.shipped());
    }

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies,
            PresetAgentInitializer presetAgents) {
        this(members, store, policies, rolePolicies, dependencies, presetAgents, null, null,
                null, null, DomainDefaultObjectGrants.shipped());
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
        String userPolicy = DomainDefaultPolicies.createObjectPolicy(
                domainId, userRoleId, DomainDefaultPolicies.USER_OBJECT_POLICY_NAME, policies, rolePolicies);
        String administratorPolicy = DomainDefaultPolicies.createObjectPolicy(
                domainId, adminRoleId, DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME, policies, rolePolicies);
        DomainDefaultPolicies.createPolicy(domainId, adminRoleId, DomainDefaultPolicies.ADMIN_DATA_POLICY_NAME,
                PolicyTypes.BUSINESS_DATA, policies, rolePolicies);
        String administratorManagement = DomainDefaultPolicies.createManagementPolicy(
                domainId, adminRoleId, DomainDefaultPolicies.ADMIN_MANAGEMENT_POLICY_NAME, policies, rolePolicies);
        store.grantManagementOperation(domainId, administratorManagement, AuthorizationWildcards.ALL);
        DomainDefaultPolicies.grantAdministratorObjects(store, domainId, administratorPolicy);
        grantUserReadManagementOperations(domainId, userRoleId, defaultGrants.userManagementOperationIds());
        presetAgents.initializeDomain(domainId);
        initializeDomainMemberDefaults(domainId);
        grantEntries(domainId, userPolicy, defaultGrants.userEntryKeys());
    }

    /** Creates the dedicated read-only management policy for the default user role and grants the given operations. */
    public String grantUserReadManagementOperations(String domainId, String userRoleId, Set<String> operations) {
        if (operations == null || operations.isEmpty()) return null;
        String policyId = DomainDefaultPolicies.createManagementPolicy(
                domainId, userRoleId, DomainDefaultPolicies.USER_READ_MANAGEMENT_POLICY_NAME, policies, rolePolicies);
        for (String operation : operations) {
            store.grantManagementOperation(domainId, policyId, operation);
        }
        return policyId;
    }

    private void grantReconciledUserReadManagementOperations(String domainId, String userRoleId, Set<String> operations) {
        if (operations.isEmpty()) return;
        String policyId = DomainDefaultPolicies.findOrCreateUserManagementPolicy(
                jdbc, policies, rolePolicies, domainId, userRoleId);
        for (String operation : operations) {
            store.grantManagementOperation(domainId, policyId, operation);
        }
    }

    List<SavePermissionReconfiguration.MissingTarget> initializeDomainMemberDefaults(String domainId) {
        String policyId = members.require(domainId).policyId();
        grantMemberManagementDefaults(domainId);
        grantDefaultPlatformComponents(domainId);
        return grantEntries(domainId, policyId, defaultGrants.memberEntryKeys()).missingTargets();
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
     * Records the current built-in entry, dependency, and SDK component baseline without backfilling
     * existing domains. Participates in the caller's transaction (such as offline 4.1.9 authorization
     * conversion) so authorization writes and baseline persistence commit or roll back atomically.
     */
    public void recordCurrentBuiltinBaseline() {
        Objects.requireNonNull(jdbc, "jdbc must not be null");
        Objects.requireNonNull(transactions, "transactions must not be null");
        Objects.requireNonNull(dependencies, "dependencies must not be null");
        transactions.executeWithoutResult(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + RECONCILE_LOCK_KEY + ")");
            ensureBaselineTable();
            writeBaseline(currentBaseline());
        });
    }

    /**
     * Reconciles built-in default entries, built-in entry dependencies, and official SDK component
     * defaults after built-in application declarations are updated at startup. Only items newly
     * introduced relative to the persisted baseline are backfilled into matching default policies or
     * policies holding {@code ENTRY/<entry>/ENTER}; removed items are never revoked and manually
     * revoked items already in the baseline are never re-added.
     */
    public List<SavePermissionReconfiguration.MissingTarget> reconcileBuiltinEntryDependencies() {
        if (jdbc == null || transactions == null || dependencies == null) return List.of();
        return transactions.execute(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + RECONCILE_LOCK_KEY + ")");
            ensureBaselineTable();
            if (!Boolean.TRUE.equals(jdbc.queryForObject(
                    "SELECT to_regclass('object_policy_grant') IS NOT NULL", Boolean.class))) {
                return List.of();
            }

            var currentByEntry = currentBaseline();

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
            var addedSdkIds = addedSdkDeps == null ? List.<String>of()
                    : addedSdkDeps.stream().map(DependencyKey::objectKey).toList();
            var addedDomainEntries = extractKeys(
                    addedByEntry.remove(BUILTIN_DOMAIN_ENTRY_DEFAULT_BASELINE_KEY), Kind.ENTRY.name());
            var addedAdminEntries = extractKeys(
                    addedByEntry.remove(BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY), Kind.ENTRY.name());
            var addedUserDeps = addedByEntry.remove(BUILTIN_USER_ENTRY_DEFAULT_BASELINE_KEY);
            var addedUserEntries = extractKeys(addedUserDeps, Kind.ENTRY.name());
            var addedUserManagementOps = extractKeys(addedUserDeps, MANAGEMENT_OBJECT_TYPE);

            var missing = new LinkedHashSet<SavePermissionReconfiguration.MissingTarget>();
            boolean backfillDomainDefaults = !addedSdkIds.isEmpty()
                    || !addedDomainEntries.isEmpty()
                    || !addedAdminEntries.isEmpty()
                    || !addedUserEntries.isEmpty()
                    || !addedUserManagementOps.isEmpty();
            if (backfillDomainDefaults || !addedByEntry.isEmpty()) {
                // Keep lock order consistent with domain deletion: RECONCILE_LOCK_KEY -> sys_domain -> sys_post/grants.
                var lockedDomains = lockAllDomains();
                if (backfillDomainDefaults) {
                    if (!addedSdkIds.isEmpty()) {
                        grantDefaultPlatformComponentsToDomains(lockedDomains, addedSdkIds);
                    }
                    for (String domainId : lockedDomains) {
                        if (!addedDomainEntries.isEmpty()) {
                            String memberPolicyId = members.require(domainId).policyId();
                            missing.addAll(grantMissingEntries(domainId, memberPolicyId, addedDomainEntries).missingTargets());
                        }
                        if (!addedAdminEntries.isEmpty()) {
                            for (String adminPolicyId : DomainDefaultPolicies.findOrCreateAdministratorObjectPolicies(
                                    jdbc, policies, rolePolicies, domainId)) {
                                missing.addAll(grantMissingEntries(domainId, adminPolicyId, addedAdminEntries).missingTargets());
                            }
                        }
                        if (!addedUserEntries.isEmpty() || !addedUserManagementOps.isEmpty()) {
                            for (var userRole : DomainDefaultPolicies.findDefaultUserObjectPolicies(jdbc, domainId)) {
                                if (!addedUserEntries.isEmpty()) {
                                    missing.addAll(grantMissingEntries(domainId, userRole.policyId(), addedUserEntries).missingTargets());
                                }
                                if (!addedUserManagementOps.isEmpty()) {
                                    grantReconciledUserReadManagementOperations(domainId, userRole.roleId(), addedUserManagementOps);
                                }
                            }
                        }
                    }
                }
            }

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

            var persistedBaseline = new LinkedHashMap<String, Set<DependencyKey>>();
            for (var item : currentByEntry.entrySet()) {
                persistedBaseline.put(item.getKey(), new LinkedHashSet<>(item.getValue()));
            }
            for (var previous : previousByEntry.entrySet()) {
                if (isRetainedDefaultEntryBaselineKey(previous.getKey())) {
                    persistedBaseline.computeIfAbsent(previous.getKey(), ignored -> new LinkedHashSet<>())
                            .addAll(previous.getValue());
                }
            }

            if (!persistedBaseline.equals(previousByEntry)) {
                writeBaseline(persistedBaseline);
                int addedDefaultEntries = addedDomainEntries.size() + addedAdminEntries.size() + addedUserEntries.size();
                log.info("Reconciled built-in entry dependency baseline: {} groups updated, {} entries with new dependencies, {} new default entry grants, {} new default SDK components, {} missing targets",
                        persistedBaseline.size(), addedByEntry.size(), addedDefaultEntries, addedSdkIds.size(), missing.size());
                if (!missing.isEmpty()) {
                    log.warn("Missing targets while backfilling built-in entry defaults or dependencies: {}", missing);
                }
            }
            return List.copyOf(missing);
        });
    }

    private static boolean isRetainedDefaultEntryBaselineKey(String key) {
        return BUILTIN_DOMAIN_ENTRY_DEFAULT_BASELINE_KEY.equals(key)
                || BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY.equals(key)
                || BUILTIN_USER_ENTRY_DEFAULT_BASELINE_KEY.equals(key);
    }

    private EntryGrantResult grantMissingEntries(String domainId, String policyId, Set<String> candidateKeys) {
        var policy = Set.of(policyId);
        var missingEntries = new LinkedHashSet<String>();
        for (String key : candidateKeys) {
            var target = new ObjectTarget(domainId, Kind.ENTRY, key);
            if (store.objectGrantsForVerbs(target, Set.of(Verb.ENTER), policy).isEmpty()) {
                missingEntries.add(key);
            }
        }
        return missingEntries.isEmpty() ? new EntryGrantResult(0, List.of()) : grantEntries(domainId, policyId, missingEntries);
    }

    private void ensureBaselineTable() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS builtin_entry_dependency_baseline (
                    entry_key VARCHAR(256) NOT NULL,
                    object_type VARCHAR(32) NOT NULL,
                    object_key VARCHAR(256) NOT NULL,
                    verb VARCHAR(32) NOT NULL,
                    PRIMARY KEY (entry_key, object_type, object_key, verb)
                )
                """);
    }

    private Map<String, Set<DependencyKey>> currentBaseline() {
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
        addDefaultEntryBaseline(currentByEntry, BUILTIN_DOMAIN_ENTRY_DEFAULT_BASELINE_KEY,
                defaultGrants.memberEntryKeys(), Set.of());
        addDefaultEntryBaseline(currentByEntry, BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY,
                defaultGrants.administratorRoleEntryKeys(), Set.of());
        addDefaultEntryBaseline(currentByEntry, BUILTIN_USER_ENTRY_DEFAULT_BASELINE_KEY,
                defaultGrants.userEntryKeys(), defaultGrants.userManagementOperationIds());
        return currentByEntry;
    }

    private static void addDefaultEntryBaseline(
            Map<String, Set<DependencyKey>> target, String baselineKey, Set<String> entryKeys, Set<String> managementOps) {
        var items = new LinkedHashSet<DependencyKey>();
        for (String entryKey : entryKeys) {
            items.add(new DependencyKey(Kind.ENTRY.name(), entryKey, Verb.ENTER.name()));
        }
        for (String operation : managementOps) {
            items.add(new DependencyKey(MANAGEMENT_OBJECT_TYPE, operation, MANAGEMENT_OPERATE_VERB));
        }
        if (!items.isEmpty()) {
            target.put(baselineKey, items);
        }
    }

    private static Set<String> extractKeys(Set<DependencyKey> deps, String objectType) {
        if (deps == null || deps.isEmpty()) return Set.of();
        var keys = new LinkedHashSet<String>();
        for (var dep : deps) {
            if (objectType.equals(dep.objectType())) {
                keys.add(dep.objectKey());
            }
        }
        return keys;
    }

    private void writeBaseline(Map<String, Set<DependencyKey>> currentByEntry) {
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
