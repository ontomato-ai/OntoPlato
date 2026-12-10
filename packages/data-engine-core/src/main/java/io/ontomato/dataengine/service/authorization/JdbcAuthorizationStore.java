package io.ontomato.dataengine.service.authorization;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Comparator;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import com.alibaba.fastjson2.JSON;
import org.springframework.context.annotation.DependsOn;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.NamedObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PendingGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.util.SystemUtils;

@Repository
@DependsOn("authorizationSchemaUpgrade")
public class JdbcAuthorizationStore {
    private static final int MANAGEMENT_POST = PolicyTypes.MANAGEMENT;
    private static final int OBJECT_POST = PolicyTypes.OBJECT;
    private static final String DOMAIN_OBJECT_GRANTS = """
            SELECT g.* FROM object_policy_grant g
            JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
            WHERE g.domain_id = :domain
            """;
    private static final String GRANT_ORDER = " ORDER BY g.policy_id, g.target_kind, g.target_key, g.verb, g.scope::text";
    private static final String ACTION_GRANTS = DOMAIN_OBJECT_GRANTS + " AND g.target_kind = 'ACTION'";
    private static final String KIND_GRANTS = DOMAIN_OBJECT_GRANTS + " AND g.target_kind IN (:kinds)";
    private static final String SUBJECT_OBJECT_GRANTS = """
            FROM object_policy_grant g
            JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
            WHERE g.domain_id = :domain AND g.target_kind = :kind
              AND g.verb IN (:verbs) AND g.policy_id IN (:policies)
            """;

    private static final String ROLE_POLICIES = """
            SELECT DISTINCT r.id AS role_id, p.id AS policy_id, p.post_type
            FROM sys_role r
            JOIN sys_role_post_rlt rp ON rp.role_id = r.id
            JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
            WHERE r.domain_id = :domain
              AND (p.post_type = :management OR (p.post_type = :object AND rp.post_type = :object))
            """;

    private static final RowMapper<PolicyRef> POLICY_REF = (row, index) ->
            new PolicyRef(row.getString("role_id"), row.getString("policy_id"),
                    row.getInt("post_type") == OBJECT_POST ? PolicyKind.OBJECT : PolicyKind.MANAGEMENT);

    private final NamedParameterJdbcTemplate jdbc;
    private final DomainMemberPolicy members;

    public JdbcAuthorizationStore(JdbcTemplate jdbc, DomainMemberPolicy members) {
        this.jdbc = new NamedParameterJdbcTemplate(jdbc);
        this.members = members;
    }

    public List<PolicyRef> policies(String domainId, Set<String> roleIds) {
        if (roleIds.isEmpty()) return List.of();
        return jdbc.query(ROLE_POLICIES + " AND r.id IN (:roles)",
                Map.of("domain", domainId, "roles", roleIds, "management", MANAGEMENT_POST, "object", OBJECT_POST),
                POLICY_REF);
    }

    public List<ObjectGrant> objectGrants(ObjectTarget target, Verb verb, Set<String> policyIds) {
        return objectGrantsForVerbs(target, Set.of(verb), policyIds);
    }

    public List<ObjectGrant> objectGrantsForVerbs(ObjectTarget target, Set<Verb> verbs, Set<String> policyIds) {
        if (policyIds.isEmpty() || verbs.isEmpty()) return List.of();
        String key = verbs.contains(Verb.CREATE) && verbs.size() == 1 ? "" : targetKey(target, verbs.iterator().next());
        return jdbc.query("SELECT g.* " + SUBJECT_OBJECT_GRANTS + " AND g.target_key = :target",
                withObjectType(Map.of("domain", target.domainId(), "kind", target.kind().name(),
                        "target", key, "verbs", verbs.stream().map(Verb::name).toList(), "policies", policyIds)),
                (rs, row) -> readGrant(rs));
    }

    public List<NamedObjectGrant> namedObjectGrants(ObjectTarget target) {
        return jdbc.query("""
                SELECT g.policy_id, p.post_name, g.domain_id, g.target_kind, g.target_key, g.verb, g.scope
                FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.target_kind = :kind AND g.target_key = :target AND g.verb <> 'CREATE'
                ORDER BY p.post_name, g.policy_id, g.verb
                """, withObjectType(Map.of("domain", target.domainId(), "kind", target.kind().name(),
                        "target", target.id())),
                (rs, row) -> new NamedObjectGrant(
                        rs.getString("policy_id"),
                        rs.getString("post_name"),
                        new ObjectTarget(rs.getString("domain_id"), Kind.valueOf(rs.getString("target_kind")),
                                rs.getString("target_key")),
                        Verb.valueOf(rs.getString("verb")),
                        JSON.parseObject(rs.getString("scope"), GrantScope.class)));
    }

    public List<ObjectGrant> objectGrantsForTargets(String domainId, Kind kind, Set<String> targetIds, Set<String> policyIds) {
        if (targetIds.isEmpty() || policyIds.isEmpty()) return List.of();
        return jdbc.query("""
                SELECT g.* FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.target_kind = :kind AND g.target_key IN (:targets)
                  AND g.policy_id IN (:policies) AND g.verb <> 'CREATE'
                """ + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "kind", kind.name(),
                        "targets", targetIds, "policies", policyIds)),
                (rs, row) -> readGrant(rs));
    }

    public Map<String, String> domainObjectPolicyNames(String domainId) {
        Map<String, String> names = new HashMap<>();
        jdbc.query("SELECT id, post_name FROM sys_post WHERE domain_id = :domain AND post_type = :objectType",
                withObjectType(Map.of("domain", domainId)), rs -> {
                    names.put(rs.getString("id"), rs.getString("post_name"));
                });
        return Map.copyOf(names);
    }

    public Map<String, String> domainRoleNames(String domainId) {
        Map<String, String> names = new HashMap<>();
        jdbc.query("SELECT id, role_name FROM sys_role WHERE domain_id = :domain",
                Map.of("domain", domainId), rs -> {
                    names.put(rs.getString("id"), rs.getString("role_name"));
                });
        return Map.copyOf(names);
    }

    public record RoleName(String id, String name) {}

    public Map<String, List<RoleName>> policyRoles(String domainId, Set<String> policyIds) {
        if (policyIds == null || policyIds.isEmpty()) return Map.of();
        Map<String, List<RoleName>> byPolicy = new HashMap<>();
        jdbc.query("""
                SELECT DISTINCT p.id AS policy_id, r.id AS role_id, r.role_name
                FROM sys_role r
                JOIN sys_role_post_rlt rp ON rp.role_id = r.id
                JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
                WHERE r.domain_id = :domain AND p.id IN (:policies)
                ORDER BY r.role_name, r.id
                """, Map.of("domain", domainId, "policies", policyIds), rs -> {
            byPolicy.computeIfAbsent(rs.getString("policy_id"), ignored -> new java.util.ArrayList<>())
                    .add(new RoleName(rs.getString("role_id"), rs.getString("role_name")));
        });
        return byPolicy;
    }

    public Map<String, Set<String>> directRoleUserIds(String domainId, Set<String> roleIds) {
        if (roleIds == null || roleIds.isEmpty()) return Map.of();
        Map<String, Set<String>> byRole = new HashMap<>();
        jdbc.query("""
                SELECT rlt.role_id, u.id AS user_id
                FROM sys_role_user_rlt rlt
                JOIN sys_role r ON r.id = rlt.role_id AND r.domain_id = :domain
                JOIN sys_domain_membership m ON m.domain_id = :domain AND m.user_id = rlt.user_id
                JOIN sys_user u ON u.id = m.user_id AND u.active = 1
                WHERE rlt.role_id IN (:roles)
                """, Map.of("domain", domainId, "roles", roleIds), rs -> {
            byRole.computeIfAbsent(rs.getString("role_id"), ignored -> new LinkedHashSet<>())
                    .add(rs.getString("user_id"));
        });
        return byRole;
    }

    public int activeDomainMemberCount(String domainId) {
        Integer count = jdbc.queryForObject("""
                SELECT COUNT(DISTINCT u.id)
                FROM sys_domain_membership m
                JOIN sys_user u ON u.id = m.user_id
                WHERE m.domain_id = :domain AND u.active = 1
                """, Map.of("domain", domainId), Integer.class);
        return count == null ? 0 : count;
    }

    public Map<Verb, Set<String>> objectKeysByVerb(String domainId, Kind kind, Set<Verb> verbs, Set<String> policyIds) {
        if (policyIds.isEmpty()) return Map.of();
        return jdbc.query("SELECT DISTINCT g.verb, g.target_key " + SUBJECT_OBJECT_GRANTS,
                withObjectType(Map.of("domain", domainId, "kind", kind.name(),
                        "verbs", verbs.stream().map(Verb::name).toList(), "policies", policyIds)), rs -> {
                    var keys = new EnumMap<Verb, Set<String>>(Verb.class);
                    while (rs.next()) keys.computeIfAbsent(Verb.valueOf(rs.getString("verb")), ignored -> new LinkedHashSet<>())
                            .add(rs.getString("target_key"));
                    return keys;
                });
    }

    public List<ObjectGrant> policyObjectGrants(String domainId, String policyId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        SystemUtils.assertParamNotEmpty(policyId, "policyId");
        return jdbc.query("""
                SELECT g.* FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.policy_id = :policy
                ORDER BY g.target_kind, g.target_key, g.verb, g.scope::text
                """, withObjectType(Map.of("domain", domainId, "policy", policyId)), (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> domainObjectGrants(String domainId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        return jdbc.query(DOMAIN_OBJECT_GRANTS + GRANT_ORDER, withObjectType(Map.of("domain", domainId)),
                (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> policyEntryGrants(String domainId, String policyId) {
        return jdbc.query(DOMAIN_OBJECT_GRANTS + " AND g.target_kind = 'ENTRY' AND g.policy_id = :policy" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "policy", policyId)), (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> applicationEntryGrants(String domainId, String applicationId) {
        // Match the first slash-delimited segment, including the bare keys accepted by the graph.
        return jdbc.query(DOMAIN_OBJECT_GRANTS + """
                 AND g.target_kind = 'ENTRY'
                 AND (g.target_key = :app OR LEFT(g.target_key, LENGTH(:prefix)) = :prefix)
                """ + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "app", applicationId, "prefix", applicationId + "/")),
                (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> policyActionGrants(String domainId, String policyId) {
        return jdbc.query(ACTION_GRANTS + " AND g.policy_id = :policy AND g.target_key <> ''" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "policy", policyId)), (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> actionPolicyGrants(String domainId, String actionId) {
        return jdbc.query(ACTION_GRANTS + " AND g.target_key = :target" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "target", actionId)), (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> policyObjectGrants(String domainId, String policyId, Set<Kind> kinds) {
        return jdbc.query(KIND_GRANTS + " AND g.policy_id = :policy AND g.target_key <> ''" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "policy", policyId, "kinds", kinds.stream().map(Kind::name).toList())),
                (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> targetObjectGrants(String domainId, String targetId, Set<Kind> kinds) {
        return jdbc.query(KIND_GRANTS + " AND g.target_key = :target" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "target", targetId, "kinds", kinds.stream().map(Kind::name).toList())),
                (rs, row) -> readGrant(rs));
    }

    public List<ObjectGrant> policyCreateGrants(String domainId, Set<String> policyIds, Set<Kind> kinds) {
        if (policyIds.isEmpty()) return List.of();
        return jdbc.query(KIND_GRANTS + " AND g.policy_id IN (:policies) AND g.verb = 'CREATE' AND g.target_key = ''" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "policies", policyIds, "kinds", kinds.stream().map(Kind::name).toList())),
                (rs, row) -> readGrant(rs));
    }

    public Set<String> policyUseKeys(String domainId, String policyId, Kind kind, Set<String> targetIds) {
        if (targetIds.isEmpty() || !ObjectPermissionVocabulary.supportsDomainWide(kind)) return Set.of();
        var verbs = kind == Kind.ACTION
                ? Set.of(Verb.EXECUTE.name())
                : ObjectPermissionVocabulary.satisfyingStoredVerbs(kind, Verb.USE).stream()
                        .map(Verb::name).collect(Collectors.toSet());
        if (verbs.isEmpty()) return Set.of();
        return Set.copyOf(jdbc.queryForList("SELECT DISTINCT g.target_key " + SUBJECT_OBJECT_GRANTS + " AND g.target_key IN (:targets)",
                withObjectType(Map.of("domain", domainId, "policies", Set.of(policyId), "kind", kind.name(),
                        "verbs", verbs, "targets", targetIds)), String.class));
    }

    public List<PolicyRef> domainRolePolicies(String domainId) {
        return jdbc.query(ROLE_POLICIES + " ORDER BY r.id, p.id, p.post_type",
                Map.of("domain", domainId, "management", MANAGEMENT_POST, "object", OBJECT_POST), POLICY_REF);
    }

    public Map<String, Map<String, ManagementOperations.Access>> domainManagementGroups(String domainId) {
        var byPolicy = new HashMap<String, Map<String, ManagementOperations.Access>>();
        jdbc.query("""
                SELECT g.policy_id, g.group_id, g.access FROM management_policy_group g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :managementType
                WHERE g.domain_id = :domain
                ORDER BY g.policy_id, g.group_id
                """, Map.of("domain", domainId, "managementType", MANAGEMENT_POST), row -> {
            byPolicy.computeIfAbsent(row.getString("policy_id"), ignored -> new java.util.LinkedHashMap<>())
                    .put(row.getString("group_id"), ManagementOperations.Access.parse(row.getString("access")));
        });
        return byPolicy;
    }

    public Map<String, ManagementOperations.Access> managementGroups(String domainId, Set<String> policyIds) {
        if (policyIds.isEmpty()) return Map.of();
        var byGroup = new java.util.LinkedHashMap<String, ManagementOperations.Access>();
        jdbc.query("""
                SELECT g.group_id, g.access FROM management_policy_group g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :managementType
                WHERE g.domain_id = :domain AND g.policy_id IN (:policies)
                ORDER BY g.group_id
                """, Map.of("domain", domainId, "policies", policyIds, "managementType", MANAGEMENT_POST), row -> {
            byGroup.merge(
                    row.getString("group_id"),
                    ManagementOperations.Access.parse(row.getString("access")),
                    ManagementOperations.Access::max);
        });
        return Map.copyOf(byGroup);
    }

    public Set<String> entryPolicies(ObjectTarget entry) {
        return Set.copyOf(jdbc.queryForList("""
                SELECT g.policy_id FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.target_kind = 'ENTRY' AND g.target_key = :entry AND g.verb = 'ENTER'
                """, withObjectType(Map.of("domain", entry.domainId(), "entry", entryKey(entry, entry.domainId()))),
                String.class));
    }

    public void withdrawEntryOpening(ObjectTarget entry, String policyId, String source) {
        jdbc.update("""
                DELETE FROM pending_policy_grant
                WHERE domain_id = :domain AND policy_id = :policy AND source = :source
                    AND entry_key = :entry AND target_kind = 'ENTRY' AND target_key = :entry AND verb = 'ENTER'
                """, Map.of("domain", entry.domainId(), "policy", policyId, "source", source,
                "entry", entryKey(entry, entry.domainId())));
    }

    public void retireEntries(String domainId, Set<String> targetKeys) {
        var params = Map.of("domain", domainId, "entries", targetKeys);
        // Serialize with dependency proposals that take a key-share lock on an entry grant.
        jdbc.queryForList("""
                SELECT target_key FROM object_policy_grant
                WHERE domain_id = :domain AND target_kind = 'ENTRY' AND target_key IN (:entries) AND verb = 'ENTER'
                FOR UPDATE
                """, params, String.class);
        jdbc.update("""
                DELETE FROM pending_policy_grant WHERE domain_id = :domain AND (
                    entry_key IN (:entries) OR (target_kind = 'ENTRY' AND target_key IN (:entries) AND verb = 'ENTER')
                )
                """, params);
        jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE domain_id = :domain AND target_kind = 'ENTRY' AND target_key IN (:entries) AND verb = 'ENTER'
                """, params);
    }

    public PolicyRef domainPolicy(String domainId) {
        return members.require(domainId);
    }

    public List<AuthorizationPolicies.ObjectPolicyCandidate> objectPolicyCandidates(String domainId) {
        List<AuthorizationPolicies.ObjectPolicyCandidate> policies = jdbc.query("""
                SELECT id, post_name FROM sys_post
                WHERE domain_id = :domain AND post_type = :objectType
                """, withObjectType(Map.of("domain", domainId)),
                (rs, row) -> new AuthorizationPolicies.ObjectPolicyCandidate(rs.getString("id"), rs.getString("post_name")));
        Set<String> ids = policies.stream()
                .map(AuthorizationPolicies.ObjectPolicyCandidate::id)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        Set<String> reserved = members.reservedPolicyIds(domainId, ids);
        return policies.stream()
                .filter(candidate -> !reserved.contains(candidate.id()))
                .sorted(Comparator.comparing(
                                AuthorizationPolicies.ObjectPolicyCandidate::name,
                                Comparator.nullsLast(String::compareToIgnoreCase))
                        .thenComparing(AuthorizationPolicies.ObjectPolicyCandidate::id))
                .toList();
    }

    private void lockObjectPolicy(String domainId, String policyId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        SystemUtils.assertParamNotEmpty(policyId, "policyId");
        if (jdbc.queryForList("""
                SELECT id FROM sys_post WHERE domain_id = :domain AND id = :policy AND post_type = :objectType FOR UPDATE
                """, withObjectType(Map.of("domain", domainId, "policy", policyId)), String.class).isEmpty()) {
            throw invalidPolicy(policyId);
        }
    }

    @Transactional
    public void replaceObjectLevel(String policyId, ObjectTarget target, Verb level) {
        var domainId = target.domainId();
        lockObjectPolicy(domainId, policyId);
        requireGrantableVerb(domainId, policyId, level);
        Map<String, Object> params = Map.of("domain", domainId, "policy", policyId,
                "kind", target.kind().name(), "target", target.id());
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb <> 'CREATE'
                """, params);
        if (level != null) {
            insertObjectGrant(new ObjectGrant(policyId, target, level, null));
        }
    }

    @Transactional
    public void replaceActionEdit(String policyId, ObjectTarget target, boolean edit) {
        var domainId = target.domainId();
        lockObjectPolicy(domainId, policyId);
        if (edit) requireGrantableVerb(domainId, policyId, Verb.EDIT);
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb = 'EDIT'
                """, Map.of("domain", domainId, "policy", policyId, "kind", Kind.ACTION.name(), "target", target.id()));
        if (edit) insertObjectGrant(new ObjectGrant(policyId, target, Verb.EDIT, null));
    }

    @Transactional
    public void replaceActionExecute(String policyId, ObjectTarget target, List<GrantScope> scopes) {
        var domainId = target.domainId();
        lockObjectPolicy(domainId, policyId);
        if (!scopes.isEmpty()) requireGrantableVerb(domainId, policyId, Verb.EXECUTE);
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb = 'EXECUTE'
                """, Map.of("domain", domainId, "policy", policyId, "kind", Kind.ACTION.name(), "target", target.id()));
        for (var scope : new LinkedHashSet<>(scopes)) {
            insertObjectGrant(new ObjectGrant(policyId, target, Verb.EXECUTE, scope));
        }
    }

    @Transactional
    public void removeActionPolicyGrants(String policyId, ObjectTarget target) {
        var domainId = target.domainId();
        lockObjectPolicy(domainId, policyId);
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb <> 'CREATE'
                """, Map.of("domain", domainId, "policy", policyId, "kind", Kind.ACTION.name(), "target", target.id()));
    }

    public Set<String> policyRoleIds(String domainId, String policyId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        SystemUtils.assertParamNotEmpty(policyId, "policyId");
        return Set.copyOf(jdbc.queryForList("""
                SELECT DISTINCT r.id FROM sys_role r
                JOIN sys_role_post_rlt rp ON rp.role_id = r.id
                JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
                WHERE r.domain_id = :domain AND p.id = :policy
                """, Map.of("domain", domainId, "policy", policyId), String.class));
    }

    public Map<String, Long> countObjectGrantsByPolicy(String domainId, Set<String> policyIds) {
        return countByPolicy("""
                SELECT policy_id, COUNT(*) AS cnt FROM object_policy_grant
                WHERE domain_id = :domain AND policy_id IN (:policies)
                GROUP BY policy_id
                """, domainId, policyIds);
    }

    public Map<String, Long> countManagementGroupsByPolicy(String domainId, Set<String> policyIds) {
        return countByPolicy("""
                SELECT policy_id, COUNT(*) AS cnt FROM management_policy_group
                WHERE domain_id = :domain AND policy_id IN (:policies)
                GROUP BY policy_id
                """, domainId, policyIds);
    }

    public Map<String, Long> countPendingGrantsByPolicy(String domainId, Set<String> policyIds) {
        return countByPolicy("""
                SELECT policy_id, COUNT(*) AS cnt FROM pending_policy_grant
                WHERE domain_id = :domain AND policy_id IN (:policies)
                GROUP BY policy_id
                """, domainId, policyIds);
    }

    private Map<String, Long> countByPolicy(String sql, String domainId, Set<String> policyIds) {
        if (policyIds == null || policyIds.isEmpty()) return Map.of();
        Map<String, Long> counts = new HashMap<>();
        jdbc.query(sql, Map.of("domain", domainId, "policies", policyIds), rs -> {
            counts.put(rs.getString("policy_id"), rs.getLong("cnt"));
        });
        return Map.copyOf(counts);
    }

    @Transactional
    public void grantObject(ObjectGrant grant) {
        var target = grant.target();
        lockObjectPolicy(target.domainId(), grant.policyId());
        requireGrantableVerb(target.domainId(), grant.policyId(), grant.verb());
        if (grant.verb() != Verb.CREATE && ObjectPermissionVocabulary.isLadderKind(target.kind())) {
            var existing = jdbc.queryForList("""
                    SELECT verb FROM object_policy_grant
                    WHERE domain_id = :domain AND policy_id = :policy
                      AND target_kind = :kind AND target_key = :target AND verb <> 'CREATE'
                    """, Map.of("domain", target.domainId(), "policy", grant.policyId(),
                    "kind", target.kind().name(), "target", target.id()), String.class);
            var existingVerbs = existing.stream().map(Verb::valueOf).collect(Collectors.toSet());
            var highest = ObjectPermissionVocabulary.highestLevel(target.kind(), existingVerbs);
            if (highest != null && ObjectPermissionVocabulary.isHigherOrEqual(target.kind(), highest, grant.verb())) {
                if (existingVerbs.size() == 1) return;
                jdbc.update("""
                        DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                            AND target_kind = :kind AND target_key = :target AND verb <> 'CREATE' AND verb <> :keep
                        """, Map.of("domain", target.domainId(), "policy", grant.policyId(),
                        "kind", target.kind().name(), "target", target.id(), "keep", highest.name()));
                return;
            }
            if (!existingVerbs.isEmpty()) {
                jdbc.update("""
                        DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                            AND target_kind = :kind AND target_key = :target AND verb <> 'CREATE'
                        """, Map.of("domain", target.domainId(), "policy", grant.policyId(),
                        "kind", target.kind().name(), "target", target.id()));
            }
        }
        insertObjectGrant(grant);
    }

    public void validateObjectPolicyGrant(ObjectGrant grant) {
        requireObjectPolicy(grant.target().domainId(), grant.policyId());
        requireGrantableVerb(grant.target().domainId(), grant.policyId(), grant.verb());
    }

    public void requireObjectPolicy(String domainId, String policyId) {
        requirePolicy(domainId, policyId, OBJECT_POST);
    }

    public void requireManagementPolicy(String domainId, String policyId) {
        requirePolicy(domainId, policyId, MANAGEMENT_POST);
    }

    private void insertObjectGrant(ObjectGrant grant) {
        jdbc.update("""
                INSERT INTO object_policy_grant (domain_id, policy_id, target_kind, target_key, verb, scope)
                VALUES (:domain, :policy, :kind, :target, :verb, CAST(:scope AS jsonb))
                ON CONFLICT DO NOTHING
                """, grantParams(grant));
    }

    @Transactional
    public void revokeObject(ObjectGrant grant) {
        requirePolicy(grant.target().domainId(), grant.policyId(), OBJECT_POST);
        Map<String, Object> params = grantParams(grant);
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb = :verb AND scope = CAST(:scope AS jsonb)
                """, params);
        if (grant.target().kind() == Kind.ENTRY && grant.verb() == Verb.ENTER) {
            jdbc.update("""
                    DELETE FROM pending_policy_grant
                    WHERE domain_id = :domain AND policy_id = :policy AND entry_key = :target
                    """, params);
        }
    }

    @Transactional
    public void retireObject(ObjectTarget target) {
        var key = Map.of("domain", target.domainId(), "kind", target.kind().name(), "target", target.id());
        jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE domain_id=:domain AND target_kind=:kind AND target_key=:target
                """, key);
        jdbc.update("""
                DELETE FROM pending_policy_grant
                WHERE domain_id=:domain AND target_kind=:kind AND target_key=:target
                """, key);
    }

    public void grantManagementGroup(String domainId, String policyId, String groupId, ManagementOperations.Access access) {
        requireManagementPolicy(domainId, policyId);
        SystemUtils.assertParamNotEmpty(groupId, "groupId");
        jdbc.update("""
                INSERT INTO management_policy_group (domain_id, policy_id, group_id, access)
                VALUES (:domain, :policy, :group, :access)
                ON CONFLICT (domain_id, policy_id, group_id) DO UPDATE SET access = EXCLUDED.access
                """, Map.of("domain", domainId, "policy", policyId, "group", groupId, "access", access.name()));
    }

    public void revokeManagementGroup(String domainId, String policyId, String groupId) {
        requireManagementPolicy(domainId, policyId);
        jdbc.update("""
                DELETE FROM management_policy_group
                WHERE domain_id = :domain AND policy_id = :policy AND group_id = :group
                """, Map.of("domain", domainId, "policy", policyId, "group", groupId));
    }

    public List<PendingGrant> pendingGrants(String domainId, String policyId) {
        return jdbc.query("""
                SELECT * FROM pending_policy_grant
                WHERE domain_id = :domain AND policy_id = :policy ORDER BY id
                """, Map.of("domain", domainId, "policy", policyId), (rs, row) -> readPending(rs));
    }

    public PendingGrant pendingGrant(String domainId, String policyId, long id) {
        requirePolicy(domainId, policyId, OBJECT_POST);
        return jdbc.queryForObject("""
                SELECT * FROM pending_policy_grant WHERE domain_id = :domain AND policy_id = :policy AND id = :id
                """, Map.of("domain", domainId, "policy", policyId, "id", id), (rs, row) -> readPending(rs));
    }

    public void addPendingGrant(PendingGrant pending) {
        ObjectGrant grant = pending.grant();
        String domainId = grant.target().domainId();
        requirePolicy(domainId, grant.policyId(), OBJECT_POST);
        SystemUtils.assertParamNotEmpty(pending.source(), "source");
        SystemUtils.assertParamNotEmpty(pending.changeKey(), "changeKey");
        Map<String, Object> params = grantParams(grant, true);
        params.put("source", pending.source());
        params.put("change", pending.changeKey());
        params.put("actor", pending.actorId());
        params.put("entry", entryKey(pending.entry(), domainId));
        jdbc.update("""
                INSERT INTO pending_policy_grant
                    (domain_id, policy_id, source, change_item_id, actor_id, entry_key, target_kind, target_key, verb, scope)
                SELECT :domain, :policy, :source, :change, :actor, :entry, :kind, :target, :verb, CAST(:scope AS jsonb)
                WHERE :entry = '' OR (:kind = 'ENTRY' AND :verb = 'ENTER') OR EXISTS (
                    SELECT 1 FROM object_policy_grant
                    WHERE domain_id = :domain AND policy_id = :policy AND target_kind = 'ENTRY'
                        AND target_key = :entry AND verb = 'ENTER'
                    FOR KEY SHARE
                )
                ON CONFLICT DO NOTHING
                """, params);
    }

    public void closePendingGrants(ObjectTarget entry, ObjectTarget target, Verb verb, GrantScope scope) {
        jdbc.update("""
                DELETE FROM pending_policy_grant WHERE domain_id = :domain AND entry_key = :entry
                    AND target_kind = :kind AND target_key = :target AND verb = :verb AND scope = CAST(:scope AS jsonb)
                """, Map.of("domain", target.domainId(), "entry", entryKey(entry, target.domainId()),
                "kind", target.kind().name(), "target", targetKey(target, verb), "verb", verb.name(),
                "scope", scopeValue(target, verb, scope, true)));
    }

    @Transactional
    public void resolvePendingGrant(String domainId, String policyId, long id, boolean confirm, GrantScope scope) {
        lockObjectPolicy(domainId, policyId);
        ObjectGrant grant = jdbc.queryForObject("""
                DELETE FROM pending_policy_grant WHERE domain_id = :domain AND policy_id = :policy AND id = :id
                RETURNING *
                """, Map.of("domain", domainId, "policy", policyId, "id", id), (rs, row) -> readGrant(rs));
        if (confirm) {
            grantObject(new ObjectGrant(policyId, grant.target(), grant.verb(), scope));
        }
    }

    public void removeObjectGrantForRestore(ObjectGrant grant) {
        // Match the same scope fields that readGrant uses, including legacy JSON with explicit null fields.
        jdbc.update("""
                DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                    AND target_kind = :kind AND target_key = :target AND verb = :verb
                    AND (scope ->> 'kind') IS NOT DISTINCT FROM (CAST(:scope AS jsonb) ->> 'kind')
                    AND (scope ->> 'className') IS NOT DISTINCT FROM (CAST(:scope AS jsonb) ->> 'className')
                    AND (scope ->> 'field') IS NOT DISTINCT FROM (CAST(:scope AS jsonb) ->> 'field')
                """, grantParams(grant));
    }

    private void requirePolicy(String domainId, String policyId, int postType) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        SystemUtils.assertParamNotEmpty(policyId, "policyId");
        if (!Boolean.TRUE.equals(jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_post WHERE domain_id = :domain AND id = :policy AND post_type = :type)
                """, Map.of("domain", domainId, "policy", policyId, "type", postType), Boolean.class))) {
            throw invalidPolicy(policyId);
        }
    }

    private static Map<String, Object> withObjectType(Map<String, Object> params) {
        var withType = new HashMap<>(params);
        withType.put("objectType", OBJECT_POST);
        return withType;
    }

    private static ResponseStatusException invalidPolicy(String policyId) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST,
                "Policy does not exist with the required type in this domain: " + policyId);
    }

    private static final String DOMAIN_POLICY_RESTRICTION = "The default domain policy cannot grant VIEW or EDIT.";
    private static final Map<Verb, String> DOMAIN_POLICY_RESTRICTIONS =
            Map.of(Verb.VIEW, DOMAIN_POLICY_RESTRICTION, Verb.EDIT, DOMAIN_POLICY_RESTRICTION);

    public Map<Verb, String> objectGrantRestrictions(String domainId, String policyId) {
        return members.isReservedPolicy(domainId, policyId) ? DOMAIN_POLICY_RESTRICTIONS : Map.of();
    }

    private void requireGrantableVerb(String domainId, String policyId, Verb verb) {
        if (verb == null || !DOMAIN_POLICY_RESTRICTIONS.containsKey(verb)) return;
        var reason = objectGrantRestrictions(domainId, policyId).get(verb);
        if (reason != null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, reason);
    }

    private static Map<String, Object> grantParams(ObjectGrant grant) {
        return grantParams(grant, false);
    }

    private static Map<String, Object> grantParams(ObjectGrant grant, boolean candidate) {
        ObjectTarget target = grant.target();
        return new HashMap<>(Map.of("domain", target.domainId(), "policy", grant.policyId(),
                "kind", target.kind().name(), "target", targetKey(target, grant.verb()), "verb", grant.verb().name(),
                "scope", scopeValue(target, grant.verb(), grant.scope(), candidate)));
    }

    private static String targetKey(ObjectTarget target, Verb verb) {
        if (verb == Verb.CREATE) return "";
        SystemUtils.assertParamNotEmpty(target.id(), "targetKey");
        return target.id();
    }

    private static String entryKey(ObjectTarget entry, String domainId) {
        if (entry == null) return "";
        SystemUtils.assertTrue(entry.kind() == Kind.ENTRY && domainId.equals(entry.domainId()),
                "Pending grant entry must belong to the target domain");
        return targetKey(entry, Verb.ENTER);
    }

    private static String scopeValue(ObjectTarget target, Verb verb, GrantScope scope, boolean candidate) {
        boolean actionExecution = target.kind() == Kind.ACTION && verb == Verb.EXECUTE;
        SystemUtils.assertTrue(actionExecution ? scope != null || candidate : scope == null,
                "Only action execution requires a scope");
        return JSON.toJSONString(scope);
    }

    private static PendingGrant readPending(ResultSet rs) throws SQLException {
        var key = rs.getString("entry_key");
        var entry = key.isEmpty() ? null : new ObjectTarget(rs.getString("domain_id"), Kind.ENTRY, key);
        return new PendingGrant(rs.getLong("id"), rs.getString("source"), rs.getString("change_item_id"), rs.getString("actor_id"), entry,
                readGrant(rs));
    }

    private static ObjectGrant readGrant(ResultSet rs) throws SQLException {
        Verb verb = Verb.valueOf(rs.getString("verb"));
        ObjectTarget target = new ObjectTarget(rs.getString("domain_id"), Kind.valueOf(rs.getString("target_kind")),
                rs.getString("target_key"));
        return new ObjectGrant(rs.getString("policy_id"), target, verb,
                JSON.parseObject(rs.getString("scope"), GrantScope.class));
    }
}
