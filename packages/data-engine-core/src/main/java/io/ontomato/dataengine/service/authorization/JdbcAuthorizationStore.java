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
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.OwnerFacts;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.DefinitionState;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.NamedObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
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

    @org.springframework.beans.factory.annotation.Autowired
    @org.springframework.context.annotation.Lazy
    private io.ontomato.dataengine.applications.ApplicationCatalog applications;

    @org.springframework.beans.factory.annotation.Autowired
    @org.springframework.context.annotation.Lazy
    private io.ontomato.dataengine.productstorage.GovernedProductStorageService products;

    boolean isPlatformApplication(String id) {
        return jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_application WHERE id = :id AND domain_id IS NULL AND kind IS NOT NULL)
                """, Map.of("id", id), Boolean.class);
    }

    public boolean registeredTarget(ObjectTarget target) {
        String domain = target.domainId();
        String id = target.id();
        return switch (target.kind()) {
            case APPLICATION -> applications.registeredApplicationIds(domain, Set.of(id)).contains(id);
            case ENTRY -> id.startsWith(GovernedEntryDependencies.OBJECT_DETAIL_PREFIX)
                    ? products.registered(domain, io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.OBJECT_DETAIL,
                            id.substring(GovernedEntryDependencies.OBJECT_DETAIL_PREFIX.length()))
                    : applications.registeredEntryIds(domain, Set.of(id)).contains(id);
            case PANEL, PROJECTION, COMPONENT, AGENT -> products.registered(domain,
                    io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.valueOf(target.kind().name()), id);
            case ACTION -> registeredRow(target, "action", "");
            case METRIC -> registeredRow(target, "metric_view", " AND scope = 'domain'");
            case WORKFLOW -> registeredRow(target, "workflow", "");
            case TRIGGER -> registeredRow(target, "trigger_def", "");
            case READ_FUNCTION, WRITE_FUNCTION -> registeredRow(target, "function",
                    " AND scope = 'domain' AND operation = '" + AuthorizationPolicies.functionOperation(target.kind()) + "'");
            case SKILL -> false;
        };
    }

    boolean registeredProductFunction(ObjectTarget target) {
        return registeredRow(target, "function", " AND operation = '"
                + io.ontomato.dataengine.bean.function.Function.OPERATION_PRODUCT + "'");
    }

    private boolean registeredRow(ObjectTarget target, String table, String qualifier) {
        return jdbc.queryForObject("SELECT EXISTS (SELECT 1 FROM " + table
                        + " WHERE domain_id = :domain AND id = :id" + qualifier + ")",
                Map.of("domain", target.domainId(), "id", target.id()), Boolean.class);
    }

    @org.springframework.beans.factory.annotation.Autowired
    private io.ontomato.dataengine.productstorage.MarketInstallationStore installations;

    public boolean deniesRequestedVerb(ObjectTarget target, Verb requested) {
        return requested == Verb.EDIT && deniesInstallationEdit(target, null);
    }

    boolean deniesInstallationEdit(ObjectTarget target, java.util.UUID installationId) {
        var kind = target.kind();
        var id = target.id();
        var domain = target.domainId();
        if (AuthorizationPolicies.builtinProduct(kind, id)) return true;
        if (kind == Kind.APPLICATION) return isPlatformApplication(id)
                || installations.blocksProductWrite(domain, kind.name(), id, installationId);
        var productKind = io.ontomato.dataengine.productstorage.GovernedProductOwnership.toStorageKind(kind);
        return productKind != null && products.authorizationReadOnly(domain, productKind, id, installationId);
    }

    boolean deniesPackageMemberEdit(ObjectTarget target, java.util.UUID installationId) {
        return AuthorizationPolicies.builtinProduct(target.kind(), target.id())
                || installations.blocksProductWrite(target.domainId(), target.kind().name(), target.id(), installationId);
    }

    public OwnerFacts storedOwnerFacts(ObjectTarget target) {
        var kind = target.kind();
        var domain = target.domainId();
        var id = target.id();
        var productKind = io.ontomato.dataengine.productstorage.GovernedProductOwnership.toStorageKind(kind);
        if (productKind != null) return products.storedAuthorizationFacts(domain, productKind, id);
        if (kind == Kind.ENTRY) return applications.entryOwnerFacts(domain, id);
        if (kind == Kind.APPLICATION) {
            return applications.find(id).filter(app -> app.getString("domainId") == null || domain.equals(app.getString("domainId")))
                    .map(JdbcAuthorizationStore::applicationOwnerFacts).orElse(null);
        }
        return kind == Kind.SKILL ? null : capabilityFacts(domain, kind, id).get(id);
    }

    private static OwnerFacts applicationOwnerFacts(com.alibaba.fastjson2.JSONObject app) {
        var owner = io.ontomato.dataengine.applications.ApplicationCatalog.ownerFacts(app);
        return owner == null ? new OwnerFacts(null, DefinitionState.PUBLISHED) : owner;
    }

    public Verb effectiveVerb(ObjectTarget target, Verb stored) {
        if (stored == Verb.EXECUTE) return isPublishedAction(target) ? Verb.EXECUTE : null;
        return effectiveObjectTier(target, stored);
    }

    private Verb effectiveObjectTier(ObjectTarget target, Verb stored) {
        if (!deniesRequestedVerb(target, stored)) return stored;
        if (ObjectPermissionVocabulary.isLadderKind(target.kind())) {
            return ObjectPermissionVocabulary.spec(target.kind()).ladder().reversed().stream()
                    .filter(verb -> !deniesRequestedVerb(target, verb)).findFirst().orElse(null);
        }
        return null;
    }

    public Map<String, OwnerFacts> publishedObjectFacts(String domain, Kind kind) {
        var productKind = io.ontomato.dataengine.productstorage.GovernedProductOwnership.toStorageKind(kind);
        if (productKind != null) return products.publishedAuthorizationFacts(domain, productKind);
        if (kind == Kind.APPLICATION || kind == Kind.ENTRY) {
            var result = new java.util.LinkedHashMap<String, OwnerFacts>();
            for (var item : applications.entriesInDomain(domain)) {
                var app = item.application();
                String id = app.getString("id");
                var facts = applicationOwnerFacts(app);
                if (kind == Kind.APPLICATION) result.put(id, facts);
                else item.entries().forEach(entry -> result.put(id + "/" + entry.id(), facts));
            }
            return result;
        }

        return capabilityFacts(domain, kind, null);
    }

    private Map<String, OwnerFacts> capabilityFacts(String domain, Kind kind, String id) {
        return switch (kind) {
            case ACTION -> capabilityFacts(domain, id, "action", "created_by",
                    "status = '" + io.ontomato.dataengine.bean.action.Action.STATUS_PENDING_REVIEW + "'", "");
            case METRIC -> capabilityFacts(domain, id, "metric_view", "created_by",
                    "status IS NULL OR status = '" + io.ontomato.dataengine.bean.metricView.MetricView.STATUS_PENDING_REVIEW + "'", id == null ? " AND scope = 'domain'" : "");
            case READ_FUNCTION, WRITE_FUNCTION -> capabilityFacts(domain, id, "function", "created_by", "NOT published",
                    " AND operation = '" + AuthorizationPolicies.functionOperation(kind) + "'" + (id == null ? " AND scope = 'domain'" : ""));
            case WORKFLOW -> capabilityFacts(domain, id, "workflow", "created_by",
                    "status = '" + io.ontomato.dataengine.bean.workflow.Workflow.STATUS_DRAFT + "'", "");
            case TRIGGER -> capabilityFacts(domain, id, "trigger_def", "creator_id",
                    "status = '" + io.ontomato.dataengine.bean.trigger.Trigger.PENDING_REVIEW + "'", "");
            default -> throw new IllegalArgumentException("No authorization directory for " + kind);
        };
    }

    private Map<String, OwnerFacts> capabilityFacts(String domain, String id, String table, String author, String draft, String filter) {
        var parameters = id == null ? Map.of("domain", domain) : Map.of("domain", domain, "id", id);
        String point = id == null ? "" : " AND id = :id";
        boolean scoped = table.equals("metric_view") || table.equals("function");
        String personal = scoped ? "scope = 'personal'" : "FALSE";
        return jdbc.query("SELECT id, " + personal + " AS personal, " + author + " AS author_id, coauthor_ids, (" + draft + ") AS draft FROM " + table
                + " WHERE domain_id = :domain" + filter + point, parameters, rs -> {
            var facts = new java.util.LinkedHashMap<String, OwnerFacts>();
            while (rs.next()) {
                facts.put(rs.getString("id"), new OwnerFacts(rs.getString("author_id"),
                        rs.getBoolean("draft") ? DefinitionState.DRAFT : DefinitionState.PUBLISHED,
                        JSON.parseArray(rs.getString("coauthor_ids"), String.class), rs.getBoolean("personal")));
            }
            return facts;
        });
    }

    private static final String PUBLISHED_ACTION_IDS = "SELECT id FROM action WHERE domain_id = :domain AND status = :published";

    private static Map<String, String> publishedActionParameters(String domain) {
        return Map.of("domain", domain, "published", io.ontomato.dataengine.bean.action.Action.STATUS_PUBLISHED);
    }

    boolean isPublishedAction(ObjectTarget target) {
        var parameters = new HashMap<>(publishedActionParameters(target.domainId()));
        parameters.put("id", target.id());
        return jdbc.queryForObject("SELECT EXISTS (" + PUBLISHED_ACTION_IDS + " AND id = :id)", parameters, Boolean.class);
    }

    public record EffectiveObjectGrant(ObjectTarget target, Verb verb, ObjectGrant source) {}

    public List<EffectiveObjectGrant> expandObjectGrants(String domain, String userId, List<ObjectGrant> grants) {
        var directories = new EnumMap<Kind, Map<String, OwnerFacts>>(Kind.class);
        var result = new java.util.ArrayList<EffectiveObjectGrant>();
        var publishedActions = grants.stream().anyMatch(grant -> grant.verb() == Verb.EXECUTE)
                ? Set.copyOf(jdbc.queryForList(PUBLISHED_ACTION_IDS, publishedActionParameters(domain), String.class))
                : Set.<String>of();
        for (var grant : grants) {
            var source = grant.target();
            var directory = directories.computeIfAbsent(source.kind(), kind -> publishedObjectFacts(domain, kind));
            var ids = AuthorizationWildcards.isWildcardKey(source.kind(), source.id())
                    ? directory.keySet() : Set.of(source.id());
            for (var id : ids) {
                var target = new ObjectTarget(domain, source.kind(), id);
                var facts = directory.get(id);
                if (facts == null || !AuthorizationWildcards.matches(target, grant)) continue;
                if (grant.verb() == Verb.EXECUTE && !publishedActions.contains(id)) continue;
                var verb = effectiveObjectTier(target, grant.verb());
                if (verb == null || (facts.state() == DefinitionState.DRAFT
                        && (verb == Verb.EXECUTE || userId == null
                            || OwnershipAdmission.decide(userId, target.kind(), verb, facts, false)
                                == OwnershipAdmission.Result.PRIVATE_DRAFT))) continue;
                result.add(new EffectiveObjectGrant(target, verb, grant));
            }
        }
        return List.copyOf(result);
    }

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
        return jdbc.query("SELECT g.* " + SUBJECT_OBJECT_GRANTS + " AND g.target_key IN (:targets)",
                withObjectType(Map.of("domain", target.domainId(), "kind", target.kind().name(),
                        "targets", AuthorizationWildcards.matchingKeys(target),
                        "verbs", verbs.stream().map(Verb::name).toList(), "policies", policyIds)),
                (rs, row) -> readGrant(rs)).stream()
                .filter(grant -> AuthorizationWildcards.matches(target, grant)).toList();
    }

    public List<NamedObjectGrant> namedObjectGrants(ObjectTarget target) {
        String reservedPolicyId = domainPolicy(target.domainId()).policyId();
        return jdbc.query("""
                SELECT g.policy_id, p.post_name, g.domain_id, g.target_kind, g.target_key, g.verb, g.scope
                FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.target_kind = :kind AND g.target_key IN (:targets)
                ORDER BY p.post_name, g.policy_id, g.verb
                """, withObjectType(Map.of("domain", target.domainId(), "kind", target.kind().name(), "targets", AuthorizationWildcards.matchingKeys(target))),
                (rs, row) -> {
                    String policyId = rs.getString("policy_id");
                    return new NamedObjectGrant(
                            policyId,
                            DomainMemberPolicy.displayName(policyId.equals(reservedPolicyId), rs.getString("post_name")),
                            new ObjectTarget(rs.getString("domain_id"), Kind.valueOf(rs.getString("target_kind")),
                                    rs.getString("target_key")),
                            Verb.valueOf(rs.getString("verb")),
                            JSON.parseObject(rs.getString("scope"), GrantScope.class));
                }).stream().filter(grant -> AuthorizationWildcards.matches(target,
                        new ObjectGrant(grant.policyId(), grant.target(), grant.verb(), grant.scope()))).toList();
    }

    public List<ObjectGrant> objectGrantsForTargets(String domainId, Kind kind, Set<String> targetIds, Set<String> policyIds) {
        if (targetIds.isEmpty() || policyIds.isEmpty()) return List.of();
        var keys = targetIds.stream().map(id -> new ObjectTarget(domainId, kind, id))
                .flatMap(target -> AuthorizationWildcards.matchingKeys(target).stream()).collect(Collectors.toSet());
        return jdbc.query(DOMAIN_OBJECT_GRANTS + " AND g.target_kind = :kind AND g.target_key IN (:targets)"
                        + " AND g.policy_id IN (:policies)" + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "kind", kind.name(), "targets", keys, "policies", policyIds)),
                (rs, row) -> readGrant(rs));
    }

    public Map<String, String> domainObjectPolicyNames(String domainId) {
        String reservedPolicyId = domainPolicy(domainId).policyId();
        Map<String, String> names = new HashMap<>();
        jdbc.query("SELECT id, post_name FROM sys_post WHERE domain_id = :domain AND post_type = :objectType",
                withObjectType(Map.of("domain", domainId)), rs -> {
                    String id = rs.getString("id");
                    names.put(id, DomainMemberPolicy.displayName(id.equals(reservedPolicyId), rs.getString("post_name")));
                });
        return Map.copyOf(names);
    }

    public Map<String, String> domainRoleNames(String domainId) {
        Map<String, String> names = new HashMap<>();
        jdbc.query("SELECT id, role_name, role_type FROM sys_role WHERE domain_id = :domain",
                Map.of("domain", domainId), rs -> {
                    boolean reserved = DomainMemberPolicy.isReservedRoleType(rs.getObject("role_type", Integer.class));
                    names.put(rs.getString("id"), DomainMemberPolicy.displayName(reserved, rs.getString("role_name")));
                });
        return Map.copyOf(names);
    }

    public record RoleName(String id, String name) {}

    public Map<String, List<RoleName>> policyRoles(String domainId, Set<String> policyIds) {
        if (policyIds == null || policyIds.isEmpty()) return Map.of();
        Map<String, List<RoleName>> byPolicy = new HashMap<>();
        jdbc.query("""
                SELECT DISTINCT p.id AS policy_id, r.id AS role_id, r.role_name, r.role_type
                FROM sys_role r
                JOIN sys_role_post_rlt rp ON rp.role_id = r.id
                JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
                WHERE r.domain_id = :domain AND p.id IN (:policies)
                ORDER BY r.role_name, r.id
                """, Map.of("domain", domainId, "policies", policyIds), rs -> {
            boolean reserved = DomainMemberPolicy.isReservedRoleType(rs.getObject("role_type", Integer.class));
            byPolicy.computeIfAbsent(rs.getString("policy_id"), ignored -> new java.util.ArrayList<>())
                    .add(new RoleName(rs.getString("role_id"), DomainMemberPolicy.displayName(reserved, rs.getString("role_name"))));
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

    private static final String ACTIVE_DOMAIN_MEMBERS = """
            FROM sys_domain_membership m
            JOIN sys_user u ON u.id = m.user_id
            WHERE m.domain_id = :domain AND u.active = 1
            """;

    public Set<String> activeDomainMemberIds(String domainId) {
        return new LinkedHashSet<>(jdbc.queryForList(
                "SELECT DISTINCT u.id " + ACTIVE_DOMAIN_MEMBERS,
                Map.of("domain", domainId), String.class));
    }

    public int activeDomainMemberCount(String domainId) {
        Integer count = jdbc.queryForObject(
                "SELECT COUNT(DISTINCT u.id) " + ACTIVE_DOMAIN_MEMBERS,
                Map.of("domain", domainId), Integer.class);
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

    public List<ObjectGrant> effectivePolicyObjectGrants(String domain, String policy) {
        var grants = policyObjectGrants(domain, policy).stream()
                .filter(grant -> ObjectPermissionVocabulary.validGrantVerb(grant.target().kind(), grant.verb())
                        && AuthorizationWildcards.validScope(grant.target(), grant.verb(), grant.scope())).toList();
        var targetKeys = new LinkedHashSet<String>();
        for (var grant : grants) {
            if (grant.target().kind() == Kind.ENTRY && !AuthorizationWildcards.isWildcardKey(Kind.ENTRY, grant.target().id())
                    && !grant.target().id().startsWith(GovernedEntryDependencies.OBJECT_DETAIL_PREFIX)) {
                targetKeys.add(grant.target().id());
            }
        }
        var entries = targetKeys.isEmpty() ? Set.<String>of() : applications.registeredEntryIds(domain, targetKeys);
        var wildcards = grants.stream().filter(grant ->
                AuthorizationWildcards.isWildcardKey(grant.target().kind(), grant.target().id())).toList();
        return grants.stream().filter(grant -> {
            var target = grant.target();
            if (AuthorizationWildcards.isGlobalWildcard(target.id())) return true;
            if (AuthorizationWildcards.isAppEntryWildcard(target.kind(), target.id())) {
                return registeredTarget(new ObjectTarget(domain, Kind.APPLICATION,
                        AuthorizationWildcards.appIdOfEntryWildcard(target.id())));
            }
            if (wildcards.stream().anyMatch(wildcard -> AuthorizationWildcards.covers(wildcard, grant))) return false;
            if (effectiveObjectTier(target, grant.verb()) == null) return false;
            return targetKeys.contains(target.id()) && target.kind() == Kind.ENTRY
                    ? entries.contains(target.id()) : registeredTarget(target);
        }).toList();
    }

    public Map<String, List<ObjectGrant>> policyObjectGrants(String domainId, Set<String> policyIds) {
        if (policyIds == null || policyIds.isEmpty()) return Map.of();
        Map<String, List<ObjectGrant>> byPolicy = new HashMap<>();
        jdbc.query("""
                SELECT g.* FROM object_policy_grant g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :objectType
                WHERE g.domain_id = :domain AND g.policy_id IN (:policies)
                ORDER BY g.policy_id, g.target_kind, g.target_key, g.verb, g.scope::text
                """, withObjectType(Map.of("domain", domainId, "policies", policyIds)), rs -> {
            var grant = readGrant(rs);
            byPolicy.computeIfAbsent(grant.policyId(), ignored -> new java.util.ArrayList<>()).add(grant);
        });
        return byPolicy;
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

    public List<ObjectGrant> effectiveApplicationEntryGrants(String domainId, String applicationId) {
        return jdbc.query(DOMAIN_OBJECT_GRANTS + """
                 AND g.target_kind = 'ENTRY'
                 AND (g.target_key = :all OR LEFT(g.target_key, LENGTH(:prefix)) = :prefix)
                """ + GRANT_ORDER,
                withObjectType(Map.of("domain", domainId, "all", AuthorizationWildcards.ALL, "prefix", applicationId + "/")),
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

    public Set<String> policyUseKeys(String domainId, String policyId, Kind kind, Set<String> targetIds) {
        if (!ObjectPermissionVocabulary.supportsDomainWide(kind)) return Set.of();
        var verbs = kind == Kind.ACTION
                ? Set.of(Verb.EXECUTE.name())
                : ObjectPermissionVocabulary.satisfyingStoredVerbs(kind, Verb.USE).stream()
                        .map(Verb::name).collect(Collectors.toSet());
        if (verbs.isEmpty()) return Set.of();
        var grants = policyObjectGrants(domainId, policyId, Set.of(kind)).stream()
                .filter(grant -> verbs.contains(grant.verb().name())).toList();
        return expandObjectGrants(domainId, null, grants).stream().map(hit -> hit.target().id())
                .filter(id -> targetIds == null || targetIds.contains(id)).collect(Collectors.toUnmodifiableSet());
    }

    public List<PolicyRef> domainRolePolicies(String domainId) {
        return jdbc.query(ROLE_POLICIES + " ORDER BY r.id, p.id, p.post_type",
                Map.of("domain", domainId, "management", MANAGEMENT_POST, "object", OBJECT_POST), POLICY_REF);
    }

    public Map<String, Set<String>> domainManagementOperations(String domainId) {
        var byPolicy = new HashMap<String, Set<String>>();
        jdbc.query("""
                SELECT g.policy_id, g.operation_id FROM management_policy_operation g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :managementType
                WHERE g.domain_id = :domain
                """, Map.of("domain", domainId, "managementType", MANAGEMENT_POST), row -> {
            byPolicy.computeIfAbsent(row.getString("policy_id"), ignored -> new java.util.HashSet<>())
                    .add(row.getString("operation_id"));
        });
        return byPolicy;
    }

    public Set<String> managementOperations(String domainId, Set<String> policyIds) {
        if (policyIds.isEmpty()) return Set.of();
        return Set.copyOf(jdbc.queryForList("""
                SELECT DISTINCT g.operation_id FROM management_policy_operation g
                JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = :managementType
                WHERE g.domain_id = :domain AND g.policy_id IN (:policies)
                """, Map.of("domain", domainId, "policies", policyIds, "managementType", MANAGEMENT_POST), String.class));
    }

    public void retireEntries(String domainId, Set<String> targetKeys) {
        var exact = targetKeys.stream().filter(key -> !AuthorizationWildcards.isWildcardKey(Kind.ENTRY, key)).toList();
        if (exact.isEmpty()) return;
        var params = Map.of("domain", domainId, "entries", exact);
        jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE domain_id = :domain AND target_kind = 'ENTRY' AND target_key IN (:entries) AND verb = 'ENTER'
                """, params);
    }

    public void retireApplicationEntries(String domainId, String appId) {
        jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE domain_id = :domain AND target_kind = 'ENTRY'
                  AND target_key <> :all
                  AND (target_key = :app OR LEFT(target_key, LENGTH(:prefix)) = :prefix)
                """, Map.of("domain", domainId, "app", appId, "prefix", appId + "/", "all", AuthorizationWildcards.ALL));
    }

    public PolicyRef domainPolicy(String domainId) {
        return members.require(domainId);
    }

    public Set<String> reservedPolicyIds(String domainId) {
        return members.reservedPolicyIds(domainId);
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
                    AND target_kind = :kind AND target_key = :target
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
                    AND target_kind = :kind AND target_key = :target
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

    public Map<String, Long> countManagementOperationsByPolicy(String domainId, Set<String> policyIds) {
        return countByPolicy("""
                SELECT policy_id, COUNT(*) AS cnt FROM management_policy_operation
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
        if (ObjectPermissionVocabulary.isLadderKind(target.kind())) {
            var existing = jdbc.queryForList("""
                    SELECT verb FROM object_policy_grant
                    WHERE domain_id = :domain AND policy_id = :policy
                      AND target_kind = :kind AND target_key = :target
                    """, Map.of("domain", target.domainId(), "policy", grant.policyId(),
                    "kind", target.kind().name(), "target", target.id()), String.class);
            var existingVerbs = existing.stream().map(Verb::valueOf).collect(Collectors.toSet());
            var highest = ObjectPermissionVocabulary.highestLevel(target.kind(), existingVerbs);
            if (highest != null && ObjectPermissionVocabulary.isHigherOrEqual(target.kind(), highest, grant.verb())) {
                if (existingVerbs.size() == 1) return;
                jdbc.update("""
                        DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                            AND target_kind = :kind AND target_key = :target AND verb <> :keep
                        """, Map.of("domain", target.domainId(), "policy", grant.policyId(),
                        "kind", target.kind().name(), "target", target.id(), "keep", highest.name()));
                return;
            }
            if (!existingVerbs.isEmpty()) {
                jdbc.update("""
                        DELETE FROM object_policy_grant WHERE domain_id = :domain AND policy_id = :policy
                            AND target_kind = :kind AND target_key = :target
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
    }

    @Transactional
    public void retireObject(ObjectTarget target) {
        if (AuthorizationWildcards.isWildcardKey(target.kind(), target.id())) return;
        var key = Map.of("domain", target.domainId(), "kind", target.kind().name(), "target", target.id());
        jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE domain_id=:domain AND target_kind=:kind AND target_key=:target
                """, key);
    }

    @Transactional
    public int retireObjectAllDomains(Kind kind, String objectId) {
        if (AuthorizationWildcards.isWildcardKey(kind, objectId)) return 0;
        return jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE target_kind = :kind AND target_key = :target
                """, Map.of("kind", kind.name(), "target", objectId));
    }

    @Transactional
    public int retireApplicationEntriesAllDomains(String applicationId) {
        return jdbc.update("""
                DELETE FROM object_policy_grant
                WHERE target_kind = 'ENTRY'
                  AND (target_key = :app OR LEFT(target_key, LENGTH(:prefix)) = :prefix)
                """, Map.of("app", applicationId, "prefix", applicationId + "/"));
    }

    public void grantManagementOperation(String domainId, String policyId, String operationId) {
        requireManagementPolicy(domainId, policyId);
        jdbc.update("""
                INSERT INTO management_policy_operation (domain_id, policy_id, operation_id)
                VALUES (:domain, :policy, :operation)
                ON CONFLICT DO NOTHING
                """, Map.of("domain", domainId, "policy", policyId, "operation", operationId));
    }

    public void revokeManagementOperation(String domainId, String policyId, String operationId) {
        jdbc.update("""
                DELETE FROM management_policy_operation
                WHERE domain_id = :domain AND policy_id = :policy AND operation_id = :operation
                """, Map.of("domain", domainId, "policy", policyId, "operation", operationId));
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
        ObjectTarget target = grant.target();
        return new HashMap<>(Map.of("domain", target.domainId(), "policy", grant.policyId(),
                "kind", target.kind().name(), "target", targetKey(target, grant.verb()), "verb", grant.verb().name(),
                "scope", scopeValue(target, grant.verb(), grant.scope())));
    }

    private static String targetKey(ObjectTarget target, Verb verb) {
        SystemUtils.assertParamNotEmpty(target.id(), "targetKey");
        return target.id();
    }

    private static String scopeValue(ObjectTarget target, Verb verb, GrantScope scope) {
        boolean actionExecution = target.kind() == Kind.ACTION && verb == Verb.EXECUTE;
        SystemUtils.assertTrue(actionExecution ? scope != null : scope == null,
                "Only action execution requires a scope");
        return JSON.toJSONString(scope);
    }

    private static ObjectGrant readGrant(ResultSet rs) throws SQLException {
        Verb verb = Verb.valueOf(rs.getString("verb"));
        ObjectTarget target = new ObjectTarget(rs.getString("domain_id"), Kind.valueOf(rs.getString("target_kind")),
                rs.getString("target_key"));
        return new ObjectGrant(rs.getString("policy_id"), target, verb,
                JSON.parseObject(rs.getString("scope"), GrantScope.class));
    }
}
