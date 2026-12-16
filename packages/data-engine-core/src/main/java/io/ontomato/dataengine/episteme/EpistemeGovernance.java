package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

/** Installation grants the package to an existing role of its administrator, not to every reader. */
@Slf4j
@Component
public class EpistemeGovernance {
    public static final String OPERATOR_POLICY_NAME = "Episteme operators";
    public static final String OPERATOR_ENTRY_ID = ApplicationEntryEvents.entryId("episteme", "episteme");
    public static final String READ_POLICY_NAME = "本体增强知识库数据读取";

    /** Summary of field-permission updates applied to one business-data policy during reconciliation. */
    public record ReadPolicyChange(
            String policyId,
            String policyName,
            boolean managed,
            List<String> addedTables,
            Map<String, List<String>> addedColumnsByTable) {}

    /** Aggregate governance reconciliation outcome for one domain. */
    public record ReconcileResult(
            int addedOperatorGrants,
            int removedOperatorGrants,
            List<ReadPolicyChange> readPolicyChanges) {
        public boolean changed() {
            return addedOperatorGrants > 0 || removedOperatorGrants > 0 || !readPolicyChanges.isEmpty();
        }
    }

    private record OperatorGrantDiff(int added, int removed) {}

    private final PostSvc policies;
    private final SysPostDao posts;
    private final SysRolePostRltDao bindings;
    private final ActionAuthorization authorization;
    private final JdbcAuthorizationStore grants;
    private final SysRoleDao roles;
    private final PostPermissionSvc dataPermissions;
    private final EpistemeActions actions;
    private final ApplicationEntryPolicies entryPolicies;

    public EpistemeGovernance(PostSvc policies, SysPostDao posts, SysRolePostRltDao bindings,
            ActionAuthorization authorization, JdbcAuthorizationStore grants, SysRoleDao roles,
            PostPermissionSvc dataPermissions, EpistemeActions actions,
            ApplicationEntryPolicies entryPolicies) {
        this.policies = policies;
        this.posts = posts;
        this.bindings = bindings;
        this.authorization = authorization;
        this.grants = grants;
        this.roles = roles;
        this.dataPermissions = dataPermissions;
        this.actions = actions;
        this.entryPolicies = entryPolicies;
    }

    public void install(User user) {
        String domainId = user.getDomainId();
        var subject = authorization.subject(user);
        String role = roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
            .filter(candidate -> Integer.valueOf(1).equals(candidate.getRoleType())
                    && subject.roles().effectiveRoleIds().contains(candidate.getId()))
            .map(candidate -> candidate.getId())
            .findFirst()
            .orElseThrow(() -> new IllegalArgumentException("A domain administrator role is required for installation"));

        installForRole(domainId, role);
    }

    /** Bootstrap grants belong only to existing domain administrator roles. */
    public void initializeAdministrators(String domainId) {
        var administrators = roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .filter(role -> Integer.valueOf(1).equals(role.getRoleType()))
                .map(io.ontomato.dataengine.dao.sys.SysRole::getId).toList();
        if (administrators.isEmpty()) throw new IllegalArgumentException("A domain administrator role is required");
        for (String role : administrators) installForRole(domainId, role);
    }

    private void installForRole(String domainId, String role) {
        var existingOperators = posts.queryList(CSysPost.builder()
                .domainIdEqual(domainId).postNameEqual(OPERATOR_POLICY_NAME).postType(PolicyTypes.OBJECT).build());
        String operatorPolicy;
        if (existingOperators.isEmpty()) {
            var post = new SysPost();
            post.setDomainId(domainId);
            post.setPostName(OPERATOR_POLICY_NAME);
            post.setPostType(PolicyTypes.OBJECT);
            operatorPolicy = policies.saveOrUpdate(post);
        } else {
            operatorPolicy = existingOperators.getFirst().getId();
        }
        var linkedOperators = bindings.queryList(CSysRolePostRlt.builder()
                .roleIdEqual(role).postIdEqual(operatorPolicy).build());
        if (linkedOperators.isEmpty()) {
            var link = new SysRolePostRlt();
            link.setId(UUID.randomUUID().toString());
            link.setRoleId(role);
            link.setPostId(operatorPolicy);
            link.setPostType(PolicyTypes.OBJECT);
            bindings.insert(link);
        }
        reconcileOperatorGrants(domainId, operatorPolicy);

        if (!hasFullDataPolicy(domainId, role)) {
            var existingRead = posts.queryList(CSysPost.builder()
                    .domainIdEqual(domainId).postNameEqual(READ_POLICY_NAME).postType(PolicyTypes.BUSINESS_DATA).build());
            String readPolicy;
            if (existingRead.isEmpty()) {
                var post = new SysPost();
                post.setDomainId(domainId);
                post.setPostName(READ_POLICY_NAME);
                post.setPostType(PolicyTypes.BUSINESS_DATA);
                post.setFullData(0);
                post.setParentId(SystemUtils.ROOT_PARENT_ID);
                readPolicy = policies.saveOrUpdate(post);
            } else {
                readPolicy = existingRead.getFirst().getId();
            }
            var linkedRead = bindings.queryList(CSysRolePostRlt.builder()
                    .roleIdEqual(role).postIdEqual(readPolicy).build());
            if (linkedRead.isEmpty()) {
                var link = new SysRolePostRlt();
                link.setId(UUID.randomUUID().toString());
                link.setRoleId(role);
                link.setPostId(readPolicy);
                link.setPostType(PolicyTypes.BUSINESS_DATA);
                bindings.insert(link);
            }
        }
        reconcileReadPolicies(domainId, Map.of());
        SaTokenSession.invalidateAuthorizationCache();
    }

    /**
     * Reconciles existing Episteme operator object grants and business-data read policies for an installed domain.
     * Never recreates policies that a domain administrator deliberately deleted.
     */
    public ReconcileResult reconcile(String domainId, Map<String, Set<String>> newlyAddedColumnsByTable) {
        int addedGrants = 0;
        int removedGrants = 0;
        var existingOperators = posts.queryList(CSysPost.builder()
                .domainIdEqual(domainId).postNameEqual(OPERATOR_POLICY_NAME).postType(PolicyTypes.OBJECT).build());
        for (SysPost operatorPolicy : existingOperators) {
            OperatorGrantDiff diff = reconcileOperatorGrants(domainId, operatorPolicy.getId());
            addedGrants += diff.added();
            removedGrants += diff.removed();
        }
        List<ReadPolicyChange> readChanges = reconcileReadPolicies(domainId, newlyAddedColumnsByTable);
        if (addedGrants > 0 || removedGrants > 0 || !readChanges.isEmpty()) {
            SaTokenSession.invalidateAuthorizationCache();
        }
        return new ReconcileResult(addedGrants, removedGrants, readChanges);
    }

    /**
     * Shared read-policy reconciliation used by installation, model refresh, and startup reconciliation:
     * <ul>
     *   <li>If the platform-managed policy {@value #READ_POLICY_NAME} exists, keeps all {@link EpistemeSchema#TABLES}
     *       tables and columns granted on it (preserving existing row rules, non-Episteme classes, and dynamic ref fields).</li>
     *   <li>For customer-defined non-full-data policies, backfills ONLY columns newly added to the physical table in this
     *       reconciliation ({@code newlyAddedColumnsByTable}) onto already-authorized {@code episteme_*} tables, leaving
     *       intentionally omitted old columns, row permissions, non-Episteme classes, and newly added tables untouched.</li>
     * </ul>
     */
    public List<ReadPolicyChange> reconcileReadPolicies(
            String domainId, Map<String, Set<String>> newlyAddedColumnsByTable) {
        Map<String, Set<String>> newCols = newlyAddedColumnsByTable == null ? Map.of() : newlyAddedColumnsByTable;
        List<SysPost> dataPolicies = posts.queryList(CSysPost.builder()
                .domainIdEqual(domainId).postType(PolicyTypes.BUSINESS_DATA).build());
        if (dataPolicies.isEmpty()) {
            return List.of();
        }
        List<ReadPolicyChange> changes = new ArrayList<>();
        for (SysPost policy : dataPolicies) {
            if (Integer.valueOf(1).equals(policy.getFullData())) {
                continue;
            }
            boolean managed = READ_POLICY_NAME.equals(policy.getPostName());
            if (!managed && newCols.isEmpty()) {
                continue;
            }
            ReadPolicyChange change = managed
                    ? reconcileManagedReadPolicy(domainId, policy)
                    : reconcileCustomReadPolicy(domainId, policy, newCols);
            if (change != null) {
                changes.add(change);
            }
        }
        return List.copyOf(changes);
    }

    private OperatorGrantDiff reconcileOperatorGrants(String domainId, String policyId) {
        Set<ObjectGrant> existing = new LinkedHashSet<>(grants.policyObjectGrants(domainId, policyId));
        List<String> enabledOperations = actions.enabledOperations();
        Set<String> enabledActionIds = new LinkedHashSet<>();
        List<ObjectGrant> requiredActions = new ArrayList<>();
        for (String operation : enabledOperations) {
            String actionId = EpistemeActions.actionId(domainId, operation);
            enabledActionIds.add(actionId);
            requiredActions.add(new ObjectGrant(policyId,
                    new ObjectTarget(domainId, Kind.ACTION, actionId),
                    Verb.EXECUTE, GrantScope.ALL));
        }
        Set<String> disabledActionIds = new LinkedHashSet<>();
        for (String operation : EpistemeActions.OPERATIONS) {
            String actionId = EpistemeActions.actionId(domainId, operation);
            if (!enabledActionIds.contains(actionId)) {
                disabledActionIds.add(actionId);
            }
        }
        int added = 0;
        for (ObjectGrant grant : requiredActions) {
            if (!existing.contains(grant)) {
                grants.grantObject(grant);
                added++;
            }
        }
        var entryResult = entryPolicies.grantEntries(domainId, policyId, Set.of(OPERATOR_ENTRY_ID));
        added += entryResult.addedGrants();
        if (!entryResult.missingTargets().isEmpty()) {
            log.warn("Missing entry dependency targets while reconciling Episteme operator policy: domain={}, policyId={}, missing={}",
                    domainId, policyId, entryResult.missingTargets());
        }
        int removed = 0;
        Set<String> removedTargets = new LinkedHashSet<>();
        for (ObjectGrant grant : existing) {
            if (grant.target().kind() == Kind.ACTION && disabledActionIds.contains(grant.target().id())) {
                if (removedTargets.add(grant.target().id())) {
                    grants.removeActionPolicyGrants(policyId, grant.target());
                }
                removed++;
            }
        }
        return new OperatorGrantDiff(added, removed);
    }

    private ReadPolicyChange reconcileManagedReadPolicy(String domainId, SysPost policy) {
        Map<String, SysDataPermission> fieldRowsByClass = fieldPermissionRowsByClass(domainId, policy.getId());
        List<String> addedTables = new ArrayList<>();
        Map<String, List<String>> addedColumnsByTable = new LinkedHashMap<>();

        for (var entry : EpistemeSchema.TABLES.entrySet()) {
            String tableName = entry.getKey();
            Set<String> expectedColumns = entry.getValue().keySet();
            SysDataPermission existing = fieldRowsByClass.get(tableName);
            if (existing == null) {
                JSONObject permission = new JSONObject();
                for (String column : expectedColumns) {
                    permission.put(column, 1);
                }
                SysDataPermission created = new SysDataPermission();
                created.setPostId(policy.getId());
                created.setClassName(tableName);
                created.setDataType(2);
                created.setPermission(permission.toJSONString());
                dataPermissions.saveOrUpdateDataPermission(created, domainId);
                addedTables.add(tableName);
                log.info("Episteme managed read policy reconciled: domain={}, policyId={}, policyName={}, table={}, addedTable=true, addedColumns={}",
                        domainId, policy.getId(), policy.getPostName(), tableName, expectedColumns);
                continue;
            }
            JSONObject permission = parseFieldPermissions(existing.getPermission());
            List<String> addedColumns = new ArrayList<>();
            for (String column : expectedColumns) {
                if (!permission.containsKey(column)) {
                    permission.put(column, 1);
                    addedColumns.add(column);
                }
            }
            if (!addedColumns.isEmpty()) {
                SysDataPermission updated = new SysDataPermission();
                updated.setId(existing.getId());
                updated.setPostId(policy.getId());
                updated.setClassName(tableName);
                updated.setDataType(2);
                updated.setPermission(permission.toJSONString());
                dataPermissions.saveOrUpdateDataPermission(updated, domainId);
                addedColumnsByTable.put(tableName, List.copyOf(addedColumns));
                log.info("Episteme managed read policy reconciled: domain={}, policyId={}, policyName={}, table={}, addedColumns={}",
                        domainId, policy.getId(), policy.getPostName(), tableName, addedColumns);
            }
        }
        if (addedTables.isEmpty() && addedColumnsByTable.isEmpty()) {
            return null;
        }
        return new ReadPolicyChange(policy.getId(), policy.getPostName(), true,
                List.copyOf(addedTables), Map.copyOf(addedColumnsByTable));
    }

    private ReadPolicyChange reconcileCustomReadPolicy(
            String domainId, SysPost policy, Map<String, Set<String>> newlyAddedColumnsByTable) {
        Map<String, SysDataPermission> fieldRowsByClass = fieldPermissionRowsByClass(domainId, policy.getId());
        Map<String, List<String>> addedColumnsByTable = new LinkedHashMap<>();

        for (var entry : newlyAddedColumnsByTable.entrySet()) {
            String tableName = entry.getKey();
            if (!EpistemeSchema.TABLES.containsKey(tableName)) {
                continue;
            }
            SysDataPermission existing = fieldRowsByClass.get(tableName);
            if (existing == null) {
                continue;
            }
            JSONObject permission = parseFieldPermissions(existing.getPermission());
            if (!hasAnyGrantedField(permission)) {
                continue;
            }
            List<String> addedColumns = new ArrayList<>();
            for (String column : entry.getValue()) {
                if (EpistemeSchema.TABLES.get(tableName).containsKey(column) && !permission.containsKey(column)) {
                    permission.put(column, 1);
                    addedColumns.add(column);
                }
            }
            if (!addedColumns.isEmpty()) {
                SysDataPermission updated = new SysDataPermission();
                updated.setId(existing.getId());
                updated.setPostId(policy.getId());
                updated.setClassName(tableName);
                updated.setDataType(2);
                updated.setPermission(permission.toJSONString());
                dataPermissions.saveOrUpdateDataPermission(updated, domainId);
                addedColumnsByTable.put(tableName, List.copyOf(addedColumns));
                log.info("Episteme custom read policy reconciled: domain={}, policyId={}, policyName={}, table={}, addedColumns={}",
                        domainId, policy.getId(), policy.getPostName(), tableName, addedColumns);
            }
        }
        if (addedColumnsByTable.isEmpty()) {
            return null;
        }
        return new ReadPolicyChange(policy.getId(), policy.getPostName(), false,
                List.of(), Map.copyOf(addedColumnsByTable));
    }

    private Map<String, SysDataPermission> fieldPermissionRowsByClass(String domainId, String policyId) {
        Map<String, SysDataPermission> byClass = new LinkedHashMap<>();
        for (SysDataPermission row : dataPermissions.getAllDataPermissionByPostId(policyId, domainId)) {
            if (!Objects.equals(1, row.getDataType()) && row.getClassName() != null) {
                byClass.put(row.getClassName(), row);
            }
        }
        return byClass;
    }

    private boolean hasFullDataPolicy(String domainId, String roleId) {
        var roleBindings = bindings.queryList(CSysRolePostRlt.builder()
                .roleIdEqual(roleId).postType(PolicyTypes.BUSINESS_DATA).build());
        if (roleBindings.isEmpty()) return false;
        Set<String> postIds = roleBindings.stream()
                .map(SysRolePostRlt::getPostId)
                .filter(Objects::nonNull)
                .collect(Collectors.toSet());
        if (postIds.isEmpty()) return false;
        return posts.getByIds(postIds).stream().anyMatch(post ->
                domainId.equals(post.getDomainId())
                        && Objects.equals(PolicyTypes.BUSINESS_DATA, post.getPostType())
                        && Integer.valueOf(1).equals(post.getFullData()));
    }

    private static JSONObject parseFieldPermissions(String raw) {
        if (raw == null || raw.isBlank()) {
            return new JSONObject();
        }
        JSONObject parsed = JSON.parseObject(raw);
        return parsed == null ? new JSONObject() : parsed;
    }

    private static boolean hasAnyGrantedField(JSONObject permission) {
        for (String key : permission.keySet()) {
            int level = permission.getIntValue(key);
            if (level == 1 || level == 2) {
                return true;
            }
        }
        return false;
    }
}
