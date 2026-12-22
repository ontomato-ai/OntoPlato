package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.DomainConfigPackage.*;
import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.RailDefaults;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.RegistrationTarget;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.episteme.EpistemeStartupReconciler;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.FunctionService;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.vector.VectorRebuildService;
import io.ontomato.dataengine.service.vector.VectorRebuildStatus;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.ComponentReferences;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.MetricViewService.DomainConfigBinding;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayDeque;
import java.util.LinkedHashMap;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Service
public class DomainConfigImportService {
    private static final String EXTERNAL_REFERENCE =
            "Target Actions or Functions are referenced by platform schedules outside the package. Resolve those task references before replacing configuration.";

    private static final List<DomainDataTable> TABLES = DomainDataTable.CONFIG_PACKAGE_TABLES;
    private static final List<DomainDataTable> DELETES = DomainDataTable.CONFIG_PACKAGE_DELETES;
    private static final String DOMAIN_SCOPE = "WITH package_domain AS (SELECT ?::text AS id)";
    private static final String SCOPE = DOMAIN_SCOPE + """
            , workflow_metrics AS (
                SELECT id, name, function_id, status FROM metric_view
                WHERE domain_id = (SELECT id FROM package_domain) AND workflow_source IS NOT NULL
            ),
            system_metrics AS (
                SELECT id, name, function_id, status FROM metric_view
                WHERE domain_id = (SELECT id FROM package_domain) AND workflow_source IS NULL AND origin = '%s'
            ),
            personal_metrics AS (
                SELECT id, name, function_id, status FROM metric_view
                WHERE domain_id = (SELECT id FROM package_domain) AND scope = 'personal'
            ),
            excluded_metrics AS (
                SELECT id, name, function_id, status FROM workflow_metrics
                UNION ALL
                SELECT id, name, function_id, status FROM system_metrics
                UNION
                SELECT id, name, function_id, status FROM personal_metrics
            ),
            system_actions AS (
                SELECT id, name, function_id FROM action
                WHERE domain_id = (SELECT id FROM package_domain) AND origin = '%s'
            ),
            product_functions AS (
                SELECT id, name FROM "function"
                WHERE domain_id = (SELECT id FROM package_domain) AND operation = '%s'
            ),
            system_functions AS (
                SELECT id, name FROM "function"
                WHERE domain_id = (SELECT id FROM package_domain)
                  AND scope = 'domain' AND operation <> '%s'
                  AND id NOT IN (SELECT function_id FROM workflow_metrics WHERE function_id IS NOT NULL)
                  AND (
                      origin = '%s'
                      OR (source_artifact IS NOT NULL AND source_artifact <> 'null'::jsonb)
                      OR id IN (SELECT function_id FROM system_actions WHERE function_id IS NOT NULL)
                      OR id IN (SELECT function_id FROM system_metrics WHERE function_id IS NOT NULL)
                  )
            ),
            personal_functions AS (
                SELECT id FROM "function"
                WHERE domain_id = (SELECT id FROM package_domain) AND scope = 'personal'
            ),
            excluded_functions AS (
                SELECT function_id AS id, id AS metric_id, NULL::varchar AS product_function_id
                FROM workflow_metrics WHERE function_id IS NOT NULL
                UNION ALL
                SELECT id, NULL::varchar AS metric_id, id AS product_function_id FROM product_functions
                UNION ALL
                SELECT id, NULL::varchar AS metric_id, NULL::varchar AS product_function_id FROM system_functions
                UNION
                SELECT id, NULL::varchar AS metric_id, NULL::varchar AS product_function_id FROM personal_functions
            ),
            excluded_targets AS (
                SELECT 'METRIC' AS target_kind, id AS target_key, id AS metric_id, NULL::varchar AS product_function_id
                FROM workflow_metrics
                UNION ALL
                SELECT 'METRIC' AS target_kind, id AS target_key, NULL::varchar AS metric_id, NULL::varchar AS product_function_id
                FROM system_metrics
                UNION ALL
                SELECT 'ACTION' AS target_kind, id AS target_key, NULL::varchar AS metric_id, NULL::varchar AS product_function_id
                FROM system_actions
                UNION ALL
                SELECT kinds.target_kind, f.id, f.metric_id, f.product_function_id
                FROM excluded_functions f CROSS JOIN (VALUES ('READ_FUNCTION'), ('WRITE_FUNCTION')) kinds(target_kind)
                WHERE f.id NOT IN (SELECT id FROM personal_functions)
            )
            """.formatted(
                    MetricView.ORIGIN_SYSTEM,
                    Action.ORIGIN_SYSTEM,
                    Function.OPERATION_PRODUCT,
                    Function.OPERATION_PRODUCT,
                    Function.ORIGIN_SYSTEM);
    private static final String DOMAIN_GRANT_TARGET = """
            AND NOT (
                (target_kind = 'METRIC' AND target_key IN (SELECT id FROM personal_metrics))
                OR (target_kind IN ('READ_FUNCTION', 'WRITE_FUNCTION') AND target_key IN (SELECT id FROM personal_functions))
            )
            """;
    private static final String BUILTIN_APPLICATIONS =
            "SELECT id FROM sys_application WHERE domain_id IS NULL AND kind IN ('native', 'link')";
    private static final String REASON_NON_MIGRATED_OBJECT_TYPE = "non_migrated_object_type";
    private static final String REASON_RETAINED_ASSET = "retained_asset";
    private static final String REASON_UNPUBLISHED_METRIC = "unpublished_metric";
    // Single-source classification for release-excluded object grants (drives both export filtering and excluded summary).
    private static final String RELEASE_SCOPE = SCOPE + """
            , release_object_grants AS (
                SELECT g.*,
                    CASE
                        WHEN g.verb <> 'CREATE' AND (g.target_kind, g.target_key) IN (SELECT target_kind, target_key FROM excluded_targets)
                            THEN '%s'
                        WHEN g.verb <> 'CREATE' AND g.target_kind = 'METRIC'
                            AND g.target_key IN (SELECT id FROM metric_view WHERE %s AND status IS DISTINCT FROM 'PUBLISHED')
                            THEN '%s'
                        WHEN g.verb <> 'CREATE' AND g.target_key <> '%s' AND (
                            (g.target_kind = 'AGENT' AND g.target_key <> '%s')
                            OR g.target_kind IN ('TRIGGER', 'WORKFLOW', 'COMPONENT', 'SKILL')
                            OR (g.target_kind IN ('PANEL', 'PROJECTION') AND NOT starts_with(g.target_key, '%s'))
                            OR (g.target_kind = 'APPLICATION' AND NOT EXISTS (
                                SELECT 1 FROM sys_application a
                                WHERE a.id = g.target_key AND a.domain_id IS NULL AND a.kind IS NOT NULL
                            ))
                            OR (g.target_kind = 'ENTRY' AND (strpos(g.target_key, '/') <= 1 OR NOT EXISTS (
                                SELECT 1 FROM sys_application a
                                WHERE a.id = split_part(g.target_key, '/', 1) AND a.domain_id IS NULL AND a.kind IS NOT NULL
                            )))
                        )
                            THEN '%s'
                    END AS excluded_reason
                FROM object_policy_grant g
                WHERE g.domain_id = (SELECT id FROM package_domain) %s
            )
            """.formatted(
                    REASON_RETAINED_ASSET,
                    METRIC_VIEW.packageWhere(),
                    REASON_UNPUBLISHED_METRIC,
                    AuthorizationWildcards.ALL,
                    OntologyAgentStore.RETRIEVER,
                    BuiltinProductIds.PREFIX,
                    REASON_NON_MIGRATED_OBJECT_TYPE,
                    DOMAIN_GRANT_TARGET);
    private static final String RELEASE_EXCLUDED_GRANT_DETAILS_SQL = """
            (SELECT coalesce(jsonb_agg(jsonb_build_object(
                'reasonCode', grp.reason_code,
                'count', grp.total,
                'kinds', grp.kinds
            ) ORDER BY CASE grp.reason_code
                WHEN '%s' THEN 1
                WHEN '%s' THEN 2
                WHEN '%s' THEN 3
                ELSE 9
            END), '[]'::jsonb)
            FROM (
                SELECT k.excluded_reason AS reason_code,
                    sum(k.kind_count)::bigint AS total,
                    jsonb_object_agg(k.target_kind, k.kind_count ORDER BY k.target_kind) AS kinds
                FROM (
                    SELECT excluded_reason, target_kind, count(*)::bigint AS kind_count
                    FROM release_object_grants
                    WHERE excluded_reason IS NOT NULL
                    GROUP BY excluded_reason, target_kind
                ) k
                GROUP BY k.excluded_reason
            ) grp)
            """.formatted(REASON_NON_MIGRATED_OBJECT_TYPE, REASON_RETAINED_ASSET, REASON_UNPUBLISHED_METRIC);
    private static final String EMBEDDING_JSON = """
            (SELECT jsonb_build_object('baseUrl', content::jsonb->'embeddingModelProperties'->'baseUrl',
                'modelName', content::jsonb->'embeddingModelProperties'->'modelName',
                'dimensions', content::jsonb->'embeddingModelProperties'->'dimensions')
                FROM business_config WHERE id = (SELECT id FROM package_domain))
            """;
    private static final String EMBEDDING_SQL = DOMAIN_SCOPE + " SELECT " + EMBEDDING_JSON + " IS NOT DISTINCT FROM ?::jsonb";
    private static final String RETAINED = "(target_kind, target_key) IN (SELECT target_kind, target_key FROM excluded_targets)";
    private static final String OBJECT_ROWS = "SELECT coalesce(jsonb_agg(to_jsonb(g)), '[]'::jsonb)::text "
            + "FROM object_policy_grant g WHERE domain_id = ?";
    private static final String GRANT_IMPACT_SQL = SCOPE + """
            , previous AS (SELECT value FROM jsonb_array_elements(?::jsonb)),
            current_grants AS (SELECT to_jsonb(g) AS value FROM object_policy_grant g WHERE domain_id = (SELECT id FROM package_domain)),
            removed AS (SELECT value FROM previous EXCEPT SELECT value FROM current_grants),
            affected_targets AS (
                SELECT t.* FROM excluded_targets t WHERE EXISTS (
                    SELECT 1 FROM removed r WHERE (r.value->>'target_kind', r.value->>'target_key') = (t.target_kind, t.target_key)
                )
            )
            SELECT jsonb_build_object(
                'removedGrants', (SELECT count(*) FROM removed),
                'removedGrantKeys', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'policyId', value->>'policy_id', 'targetKind', value->>'target_kind', 'targetId', value->>'target_key',
                    'verb', value->>'verb')), '[]'::jsonb) FROM removed),
                'removedWorkflowGrants', (SELECT count(*) FROM removed r WHERE (r.value->>'target_kind', r.value->>'target_key') IN
                    (SELECT target_kind, target_key FROM excluded_targets WHERE metric_id IS NOT NULL)),
                'removedProductGrants', (SELECT count(*) FROM removed r WHERE (r.value->>'target_kind', r.value->>'target_key') IN
                    (SELECT target_kind, target_key FROM excluded_targets WHERE product_function_id IS NOT NULL)),
                'preservedGrants', (SELECT count(*) FROM (SELECT value FROM previous INTERSECT SELECT value FROM current_grants) kept),
                'restoredGrants', (SELECT count(*) FROM (SELECT value FROM current_grants EXCEPT SELECT value FROM previous) restored),
                'workflowMetrics', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'name', name) ORDER BY id), '[]'::jsonb)
                    FROM workflow_metrics WHERE id IN (SELECT metric_id FROM affected_targets)),
                'productFunctions', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'name', name) ORDER BY id), '[]'::jsonb)
                    FROM product_functions WHERE id IN (SELECT product_function_id FROM affected_targets)))::text
            """;

    private static String tablesJson(boolean release) {
        String metricFilter = release ? " AND status = 'PUBLISHED'" : "";
        return "jsonb_build_object(" + TABLES.stream().map(table -> {
            if (table == OBJECT_POLICY_GRANT && release) {
                return "'" + table.key() + "', (SELECT coalesce(jsonb_agg(to_jsonb(t) - 'excluded_reason' ORDER BY "
                        + String.join(", ", table.keys()) + "), '[]'::jsonb) FROM release_object_grants t WHERE t.excluded_reason IS NULL)";
            }
            String row = switch (table) {
                case DOMAIN_RAIL_DEFAULT -> release ? """
                        to_jsonb(t) || jsonb_build_object('builtin_applications', (SELECT coalesce(jsonb_agg(id ORDER BY id), '[]'::jsonb)
                            FROM (%s) builtins WHERE EXISTS (SELECT FROM jsonb_array_elements(t.items) item
                                WHERE item ->> 'kind' = 'application' AND item ->> 'id' = builtins.id)))
                        """.formatted(BUILTIN_APPLICATIONS) : "to_jsonb(t)";
                case METRIC_VIEW, FUNCTION -> "to_jsonb(t) - 'scope'";
                case JSON_RULE -> "to_jsonb(t) - 'revision' - 'updated_at'";
                case OBJECT_POLICY_GRANT -> "CASE WHEN " + RETAINED
                        + " THEN to_jsonb(t) || '{\"retained_asset_target\":true}'::jsonb ELSE to_jsonb(t) END";
                default -> "to_jsonb(t)";
            };
            String filter = switch (table) {
                case METRIC_VIEW -> metricFilter;
                case OBJECT_POLICY_GRANT -> DOMAIN_GRANT_TARGET;
                case METRIC_VIEW_BINDING -> " AND metric_view_id IN (SELECT id FROM metric_view WHERE " + METRIC_VIEW.packageWhere() + metricFilter + ")";
                default -> "";
            };
            return "'" + table.key() + "', (SELECT coalesce(jsonb_agg(" + row + " ORDER BY "
                    + String.join(", ", table.keys()) + "), '[]'::jsonb) FROM " + table.sql()
                    + " t WHERE " + table.packageWhere() + filter + ")";
        }).collect(Collectors.joining(", ")) + ")";
    }

    private static final Map<String, DomainDataTable> REFERENCES = Map.of("function_id", FUNCTION, "post_id", SYS_POST,
            "policy_id", SYS_POST, "role_id", SYS_ROLE, "org_id", SYS_ORG_UNIT, "position_id", SYS_ORG_POSITION,
            "metric_view_id", METRIC_VIEW);

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final ObjectMapper json;
    private final UserSvc users;
    private final FunctionService functions;
    private final MetricViewService metrics;
    private final VectorRebuildService vectors;
    private final OntologyScheduleReferences schedules;
    private final AuthorizationPolicies policies;
    private final AdminService admin;
    private final ActionService actions;
    private final KnowledgeService knowledge;
    private final OrganizationSvc organizations;
    private final PostSvc posts;
    private final RoleSvc roles;
    private final PostPermissionSvc permissions;
    private final GovernedProductStorageService products;
    private final EpistemeStartupReconciler episteme;
    private final AgentRuntimeClient runtime;
    private final MarketInstallationStore installations;
    @Autowired
    private RailDefaults railDefaults;

    @org.springframework.beans.factory.annotation.Autowired
    public DomainConfigImportService(JdbcTemplate jdbc, TransactionTemplate transactions, ObjectMapper json, UserSvc users,
            FunctionService functions, MetricViewService metrics, VectorRebuildService vectors,
            OntologyScheduleReferences schedules,
            AuthorizationPolicies policies, AdminService admin, ActionService actions, KnowledgeService knowledge,
            OrganizationSvc organizations, PostSvc posts, RoleSvc roles, PostPermissionSvc permissions,
            GovernedProductStorageService products, EpistemeStartupReconciler episteme, AgentRuntimeClient runtime, MarketInstallationStore installations) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.json = json;
        this.users = users;
        this.functions = functions;
        this.metrics = metrics;
        this.vectors = vectors;
        this.schedules = schedules;
        this.policies = policies;
        this.admin = admin;
        this.actions = actions;
        this.knowledge = knowledge;
        this.organizations = organizations;
        this.posts = posts;
        this.roles = roles;
        this.permissions = permissions;
        this.products = products;
        this.episteme = episteme;
        this.runtime = runtime;
        this.installations = installations;
    }

    public record ImportRequest(String targetDomainId, JsonNode bundle, JsonNode expectedTables) {}
    public record AffectedAsset(String id, String name) {}
    public record IdMapping(String from, String to) {}
    public record SkippedGrant(String table, int row, String policyId, Kind targetKind, String targetKey, Verb verb, JsonNode scope) {}
    private record GrantDiff(long removedGrants, long removedWorkflowGrants, long removedProductGrants,
            long preservedGrants, long restoredGrants, List<AffectedAsset> workflowMetrics, List<AffectedAsset> productFunctions,
            List<MarketInstallationStore.Grant> removedGrantKeys) {}
    public record GrantImpact(long removedGrants, long removedWorkflowGrants, long removedProductGrants,
            List<AffectedAsset> workflowMetrics, List<AffectedAsset> productFunctions,
            long preservedGrants, long restoredGrants, List<SkippedGrant> skippedGrants) {}
    public record SkippedRailDefault(String kind, String id, String reason) {}
    public record MarketInputImpact(String key, String targetId, String mappedTargetId, List<String> usePoints) {}
    public record MarketImpact(java.util.UUID instanceId, String id, List<MarketInputImpact> inputsToConfirm,
            List<MarketInstallationStore.Grant> grantsToRestore) {}
    public record ImportResult(Map<String, Integer> counts, Map<String, List<IdMapping>> idMap,
            GrantImpact authorizationChanges, List<SkippedRailDefault> skippedRailDefaults,
            List<MarketImpact> marketInstallations) {}

    public JsonNode snapshot(String domain, String kind) throws JsonProcessingException {
        return snapshot(domain, kind, Locale.SIMPLIFIED_CHINESE);
    }

    public JsonNode snapshot(String domain, String kind, Locale locale) throws JsonProcessingException {
        boolean release = !backup(kind);
        String sql = (release ? RELEASE_SCOPE : SCOPE) + """
                SELECT jsonb_build_object(
                    'format', '%s', 'formatVersion', %d, 'kind', '%s',
                    'domain', (SELECT to_jsonb(d) FROM sys_domain d WHERE id = (SELECT id FROM package_domain)),
                    'users', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'loginCode', u.login_code,
                        'userName', u.user_name, 'isAdmin', m.is_admin) ORDER BY u.id), '[]'::jsonb)
                        FROM sys_domain_membership m JOIN sys_user u ON u.id = m.user_id
                        WHERE m.domain_id = (SELECT id FROM package_domain)),
                    'embedding', %s,
                    'tables', %s,
                    'excluded', jsonb_build_object(
                        'metric_view', (SELECT count(*) FROM excluded_metrics WHERE id NOT IN (SELECT id FROM personal_metrics)%s),
                        'function', (SELECT count(DISTINCT function_id) FROM workflow_metrics),
                        'product_function', (SELECT count(*) FROM product_functions),
                        'system_action', (SELECT count(*) FROM system_actions),
                        'system_function', (SELECT count(*) FROM system_functions),
                        'object_policy_grant', %s,
                        'object_policy_grant_details', %s))::text
                """.formatted(FORMAT, VERSION, kind, EMBEDDING_JSON, tablesJson(release),
                        release ? " AND status = 'PUBLISHED'" : "",
                        release ? "(SELECT count(*) FROM release_object_grants WHERE excluded_reason IS NOT NULL)" : "0",
                        release ? RELEASE_EXCLUDED_GRANT_DETAILS_SQL : "'[]'::jsonb");
        JsonNode result = json.readTree(jdbc.queryForObject(sql, String.class, domain));
        if (release && hasVectorRows(result.path("tables"))
                && vectors.status(domain).getState() != VectorRebuildStatus.State.READY)
            throw invalid("Source vectors are not ready; finish the vector rebuild before exporting a release");
        if (runtime != null && result instanceof ObjectNode root) {
            try {
                JSONObject snapshot = runtime.json(domain, "domain-config-export", "/v1/egress/policy", "GET", null, null);
                JSONObject domainPolicy = snapshot.getJSONObject("domain");
                if (domainPolicy != null) {
                    root.set("sandboxEgressPolicy", json.readTree(domainPolicy.toJSONString()));
                }
            } catch (Exception error) {
                throw new ServiceException("Failed to export domain sandbox egress policy", error);
            }
        }
        if (release) {
            for (var row : result.path("tables").path(DOMAIN_RAIL_DEFAULT.key())) {
                var refs = RailDefaults.parseItems(row.path("items"));
                var agents = ((ObjectNode) row).putObject("preset_agents");
                var agentIds = refs.stream().filter(item -> RailDefaults.AGENT.equals(item.kind()))
                        .map(RailDefaults.Item::id).collect(Collectors.toSet());
                if (!agentIds.isEmpty()) {
                    railDefaults.presetKinds(domain).forEach((id, preset) -> {
                        if (agentIds.contains(id)) agents.put(id, preset);
                    });
                }
            }
        }
        enrichExcludedReasons(result, release, locale);
        return result;
    }

    private static void enrichExcludedReasons(JsonNode result, boolean release, Locale locale) {
        if (!(result instanceof ObjectNode root) || !(root.get("excluded") instanceof ObjectNode excluded)) return;
        boolean english = locale != null && "en".equalsIgnoreCase(locale.getLanguage());
        List<String> parts = new ArrayList<>();
        boolean excludedAssets = excluded.path("metric_view").asLong(0) > 0
                || excluded.path("function").asLong(0) > 0
                || excluded.path("product_function").asLong(0) > 0
                || excluded.path("system_action").asLong(0) > 0
                || excluded.path("system_function").asLong(0) > 0;
        if (excludedAssets) {
            parts.add(english
                    ? "Excluded workflow-owned metrics, product-published functions, and system-owned assets that stay in the target domain."
                    : "排除了由工作流、产品发布或系统安装器拥有的指标、动作与函数，这些资产留在各自域内。");
        }
        if (excluded.get("object_policy_grant_details") instanceof ArrayNode details) {
            for (JsonNode item : details) {
                if (!(item instanceof ObjectNode detail)) continue;
                String reason = describeExcludedGrantDetail(
                        detail.path("reasonCode").asText(""),
                        detail.path("count").asLong(0),
                        formatKindCounts(detail.get("kinds")),
                        english);
                detail.put("reason", reason);
                parts.add(reason);
            }
        }
        if (!parts.isEmpty()) {
            excluded.put("reason", String.join(english ? " " : "", parts));
        } else if (release) {
            excluded.put("reason", english
                    ? "Assets owned by workflows or product publication and grants referencing non-migrated domain-scoped objects are outside the release package."
                    : "由工作流或产品发布拥有的资产，以及指向不随域配置迁移的对象实例的授权，均不在发布包范围内。");
        } else {
            excluded.put("reason", english
                    ? "Owned by workflows or product publication and outside the domain configuration package."
                    : "由工作流或应用发布拥有，不在域配置包范围内。");
        }
    }

    private static String describeExcludedGrantDetail(String reasonCode, long count, String kinds, boolean english) {
        return switch (reasonCode) {
            case REASON_NON_MIGRATED_OBJECT_TYPE -> english
                    ? "Skipped " + count + " object grant(s) referencing non-migrated domain-scoped objects (" + kinds
                            + "); those objects stay in their own domains and are not included in the package."
                    : "跳过 " + count + " 条指向不随域配置迁移的对象实例的授权（" + kinds + "），这些对象留在各自域内、不在配置包中。";
            case REASON_RETAINED_ASSET -> english
                    ? "Skipped " + count + " object grant(s) referencing workflow metrics, product functions, or system-owned assets (" + kinds
                            + "); those retained assets are excluded from release packages."
                    : "跳过 " + count + " 条指向工作流指标、产品函数或系统保留资产的授权（" + kinds + "），这些保留资产不随发布包迁移。";
            case REASON_UNPUBLISHED_METRIC -> english
                    ? "Skipped " + count + " object grant(s) referencing unpublished metrics (" + kinds
                            + "); release packages include only published metrics."
                    : "跳过 " + count + " 条指向未发布指标的授权（" + kinds + "），发布包仅包含已发布指标。";
            default -> english
                    ? "Skipped " + count + " excluded object grant(s) (" + kinds + ")."
                    : "跳过 " + count + " 条被排除的对象授权（" + kinds + "）。";
        };
    }

    private static String formatKindCounts(JsonNode kindsNode) {
        if (!(kindsNode instanceof ObjectNode kinds) || kinds.isEmpty()) return "";
        List<String> entries = new ArrayList<>();
        kinds.fields().forEachRemaining(entry -> entries.add(entry.getKey() + ": " + entry.getValue().asLong(0)));
        return String.join(", ", entries);
    }

    private static boolean hasVectorRows(JsonNode tables) {
        return List.of(ACTION, METRIC_VIEW, METRIC_VIEW_BINDING, KNOWLEDGEINDEX).stream()
                .anyMatch(table -> !tables.path(table.key()).isEmpty());
    }

    public void requireVersion(JsonNode bundle, Locale locale) {
        DomainConfigPackage.requireVersion(bundle, locale);
    }

    public void preflight(ImportRequest request, User actor, Locale locale) {
        var prepared = validate(request, actor, locale);
        transactions.executeWithoutResult(status -> {
            status.setRollbackOnly();
            apply(prepared, request, actor, locale, true);
        });
    }

    private record GrantRow(Row row, ObjectGrant grant, boolean retained, DomainDataTable targetTable) {}
    private record Prepared(DomainConfigPackage bundle, List<GrantRow> grants) {}

    private Prepared validate(ImportRequest request, User actor, Locale locale) {
        String domain = actor.getDomainId();
        var bundle = DomainConfigPackage.parse(request.bundle(), request.expectedTables(), domain, locale);
        var byId = rowsById(bundle);
        validateReferences(bundle, byId);
        var grants = validateGrants(bundle, byId, domain);
        for (Row row : bundle.tables().get(MANAGEMENT_POLICY_OPERATION)) {
            row.save(() -> {
                policies.validateRestoredManagementOperation(
                        row.required("operation_id"),
                        byId.get(SYS_POST).get(row.text("policy_id")).intValue("post_type"));
                return null;
            });
        }
        if (hasVectorRows(request.bundle().path("tables")) && request.bundle().get("embedding") == null)
            throw invalid("Source and target Embedding URL, model and dimensions differ. Align them before importing.");
        if (bundle.sandboxEgressPolicy() != null && runtime != null) {
            try {
                runtime.json(
                        domain,
                        "domain-config-validate",
                        "/v1/egress/policy/validate",
                        "POST",
                        JSON.parseObject(bundle.sandboxEgressPolicy().toString()),
                        null);
            } catch (AgentHttpException error) {
                if (error.status() == 400) {
                    throw invalid("sandboxEgressPolicy: " + error.getMessage());
                }
                throw new ServiceException("Failed to validate sandbox egress policy", error);
            } catch (Exception error) {
                throw new ServiceException("Failed to validate sandbox egress policy", error);
            }
        }
        return new Prepared(bundle, grants);
    }

    private void requireTargetVectors(JsonNode bundle, String domain) {
        if (hasVectorRows(bundle.path("tables"))) {
            JsonNode embedding = bundle.get("embedding");
            if (embedding == null || !jdbc.queryForObject(EMBEDDING_SQL, Boolean.class, domain,
                    embedding.isNull() ? null : embedding.toString()))
                throw invalid("Source and target Embedding URL, model and dimensions differ. Align them before importing.");
            if (vectors.status(domain).getState() != VectorRebuildStatus.State.READY)
                throw invalid("Target vectors are not ready; finish the existing vector rebuild first");
        }
    }

    private static Map<DomainDataTable, Map<String, Row>> rowsById(DomainConfigPackage bundle) {
        Map<DomainDataTable, Map<String, Row>> byId = new EnumMap<>(DomainDataTable.class);
        bundle.tables().forEach((table, rows) -> {
            if (table.keys().size() == 1) byId.put(table, rows.stream()
                    .collect(Collectors.toMap(row -> row.text(table.id()), row -> row)));
        });
        return byId;
    }

    private static void validateReferences(DomainConfigPackage bundle, Map<DomainDataTable, Map<String, Row>> byId) {
        Set<String> members = bundle.members().stream().map(Member::id).collect(Collectors.toSet());
        bundle.tables().forEach((table, rows) -> {
            for (Row row : rows) {
                REFERENCES.forEach((field, owner) -> {
                    if (table.columns.containsKey(field)) {
                        boolean required = switch (field) {
                            case "function_id" -> table == ACTION || table == METRIC_VIEW;
                            default -> true;
                        };
                        reference(row, field, byId.get(owner).keySet(), required);
                    }
                });
                if (table.columns.containsKey("parent_id")
                        && !SystemUtils.ROOT_PARENT_ID.equals(row.text("parent_id")))
                    reference(row, "parent_id", byId.get(table).keySet(), false);
                if (table.columns.containsKey("source_id"))
                    reference(row, "source_id", byId.get(orgTable(row, "grant_type")).keySet(), true);
                if (table.columns.containsKey("target_id"))
                    reference(row, "target_id", byId.get(orgTable(row, "scope_type")).keySet(), false);
                if (table.columns.containsKey("user_id"))
                    reference(row, "user_id", members, table != SYS_ORG_GRANT_SCOPE);
            }
        });
    }

    private static DomainDataTable orgTable(Row row, String type) {
        return "position".equals(row.text(type)) ? SYS_ORG_POSITION : SYS_ORG_UNIT;
    }

    private static void reference(Row row, String field, Set<String> ids, boolean required) {
        String id = row.text(field);
        if (id == null || id.isEmpty()) {
            if (required) throw row.invalid("missing " + field + " reference");
        } else if (!ids.contains(id)) {
            throw row.invalid("unresolved " + field + " reference " + id);
        }
    }

    private List<GrantRow> validateGrants(DomainConfigPackage bundle, Map<DomainDataTable, Map<String, Row>> byId,
                                          String domain) {
        List<GrantRow> grants = new ArrayList<>();
        Map<RegistrationTarget, Row> external = new LinkedHashMap<>();
        Set<ObjectGrant> seen = new LinkedHashSet<>();
        for (Row row : bundle.tables().get(OBJECT_POLICY_GRANT)) {
            String policyId = row.required("policy_id");
            Kind kind = row.save(() -> Kind.valueOf(row.required("target_kind")));
            Verb verb = row.save(() -> Verb.valueOf(row.required("verb")));
            var grant = new ObjectGrant(policyId, new ObjectTarget(domain, kind, row.text("target_key")), verb,
                    row.payload("scope"));
            row.save(() -> {
                policies.validateRestoredObjectGrant(grant, byId.get(SYS_POST).get(policyId).intValue("post_type"));
                return null;
            });
            if (!seen.add(grant)) throw row.invalid("duplicate object grant");
            boolean retained = row.flag(RETAINED_TARGET);
            DomainDataTable owner = switch (kind) {
                case ACTION -> ACTION;
                case READ_FUNCTION, WRITE_FUNCTION -> FUNCTION;
                case METRIC -> METRIC_VIEW;
                default -> null;
            };
            String key = grant.target().id();
            if (AuthorizationWildcards.isGlobalWildcard(key)) {
                if (retained) throw row.invalid("a wildcard is not a retained asset target");
                grants.add(new GrantRow(row, grant, false, null));
                continue;
            }
            if (AuthorizationWildcards.isAppEntryWildcard(kind, key)) {
                String app = AuthorizationWildcards.appIdOfEntryWildcard(key);
                if (retained || !bundle.sourceDomain().equals(domain)
                        && !jdbc.queryForObject("SELECT EXISTS (SELECT 1 FROM sys_application WHERE domain_id IS NULL AND kind IS NOT NULL AND id = ?)", Boolean.class, app)) {
                    throw row.invalid("an application entry wildcard requires the original domain or a built-in application");
                }
                external.putIfAbsent(new RegistrationTarget(Kind.APPLICATION, app), row);
                grants.add(new GrantRow(row, grant, false, null));
                continue;
            }
            if (retained && owner == null)
                throw row.invalid("invalid retained asset target " + kind + "/" + key);
            if (retained && byId.get(owner).containsKey(key))
                throw row.invalid("retained_asset_target refers to a definition already in the package: " + kind + "/" + key);
            if (!retained) {
                if (owner == null) {
                    external.putIfAbsent(new RegistrationTarget(kind, key), row);
                } else {
                    Row target = byId.get(owner).get(key);
                    if (target == null || (owner == FUNCTION
                            && !AuthorizationPolicies.functionOperation(kind).equals(target.text("operation"))))
                        throw row.invalid("no matching package definition for " + kind + ", key " + key);
                }
            }
            grants.add(new GrantRow(row, grant, retained, owner));
        }
        requireExternalTargets(domain, external);
        return grants;
    }

    void requireExternalTargets(String domain, Map<RegistrationTarget, Row> external) {
        external.forEach((target, row) -> {
            if (!policies.registeredObjectTarget(new ObjectTarget(domain, target.kind(), target.key()))) {
                throw row.invalid("no owner registration for " + target.kind() + ", key " + target.key());
            }
        });
    }

    public ImportResult replace(ImportRequest request, User actor, Locale locale) {
        var prepared = validate(request, actor, locale);
        String domain = actor.getDomainId();
        com.alibaba.fastjson2.JSONObject previousEgress = null;
        if (prepared.bundle().sandboxEgressPolicy() != null && runtime != null) {
            try {
                com.alibaba.fastjson2.JSONObject current = runtime.json(
                        domain, "domain-config-import", "/v1/egress/policy", "GET", null, null);
                previousEgress = current == null ? null : current.getJSONObject("domain");
            } catch (Exception error) {
                throw new ServiceException("Failed to read current domain sandbox egress policy before restore", error);
            }
        }
        boolean[] egressWritten = {false};
        ImportResult result;
        try {
            result = transactions.execute(status -> apply(prepared, request, actor, locale, false, egressWritten));
        } catch (RuntimeException error) {
            if (egressWritten[0] && previousEgress != null && runtime != null) {
                try {
                    runtime.json(domain, "domain-config-import-rollback", "/v1/egress/policy", "PUT", previousEgress, null);
                } catch (Exception ignored) {
                    // Best-effort compensation when database commit fails after runtime policy write.
                }
            }
            throw error;
        }
        SaTokenSession.invalidateAuthorizationCache();
        return result;
    }

    private ImportResult apply(Prepared prepared, ImportRequest request, User actor, Locale locale, boolean dryRun) {
        return apply(prepared, request, actor, locale, dryRun, null);
    }

    private ImportResult apply(
            Prepared prepared, ImportRequest request, User actor, Locale locale, boolean dryRun, boolean[] egressWritten) {
        var bundle = prepared.bundle();
        String domain = actor.getDomainId();
        if (!dryRun && episteme != null) {
            episteme.acquireReconciliationLock();
        }
        if (!dryRun) {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");
        }
        String lockMode = dryRun ? "ROW EXCLUSIVE" : "SHARE ROW EXCLUSIVE";
        jdbc.execute("LOCK TABLE " + TABLES.stream().map(DomainDataTable::sql).collect(Collectors.joining(", "))
                + " IN " + lockMode + " MODE");
        if (!jdbc.queryForObject("SELECT EXISTS(SELECT 1 FROM sys_domain WHERE id = ?)", Boolean.class, domain))
            throw new ResponseStatusException(HttpStatus.CONFLICT, "TARGET_NOT_FOUND");
        if (!jdbc.queryForObject(SCOPE + "SELECT " + tablesJson(false) + " = ?::jsonb", Boolean.class,
                domain, request.expectedTables().toString()))
            throw new ResponseStatusException(HttpStatus.CONFLICT, "TARGET_CHANGED");
        requireTargetVectors(request.bundle(), domain);
        requireNoScheduleReferences(request.expectedTables());
        if (!dryRun) {
            for (var item : prepared.grants()) {
                var target = item.grant().target();
                if (target.kind() == Kind.COMPONENT
                        && ComponentReferences.isPlatformComponent(target.id())
                        && !products.registered(domain, ProductStorageTypes.Kind.COMPONENT, target.id())) {
                    throw item.row().invalid("no owner registration for " + target.kind() + ", key " + target.id());
                }
            }
        }

        String previousGrants = dryRun ? null : jdbc.queryForObject(OBJECT_ROWS, String.class, domain);
        var ids = mapIds(bundle, domain);
        var installed = dryRun ? List.<MarketInstallationStore.Installation>of() : installations.list(domain);
        var before = marketInputSnapshots(domain, installed);
        var memberIds = restoreMembers(bundle, actor);
        remapRows(bundle, domain, ids, memberIds);
        deleteReplacedRows(bundle, domain);
        var counts = restoreRows(bundle, domain, ids, memberIds, locale);
        var skippedRailDefaults = restoreRailDefaults(bundle, domain, counts);
        EpistemeStartupReconciler.ReconcileStep epistemeStep =
                !dryRun && episteme != null ? episteme.reconcileSchemaAndActionsIfInstalled(domain) : null;
        List<SkippedGrant> skipped = restoreGrants(prepared.grants(), domain, ids, bundle);
        if (dryRun) return null;
        if (epistemeStep != null) {
            episteme.reconcileGovernanceAndWorkflowInTransaction(domain, epistemeStep);
        }

        counts.put(OBJECT_POLICY_GRANT.key(), jdbc.queryForObject(
                "SELECT count(*) FROM object_policy_grant WHERE domain_id = ?", Integer.class, domain));

        GrantDiff diff = JSON.parseObject(jdbc.queryForObject(GRANT_IMPACT_SQL, String.class, domain, previousGrants), GrantDiff.class);
        var impact = new GrantImpact(diff.removedGrants(), diff.removedWorkflowGrants(), diff.removedProductGrants(),
                diff.workflowMetrics(), diff.productFunctions(),
                diff.preservedGrants(), diff.restoredGrants(), skipped);
        Map<String, List<IdMapping>> report = new LinkedHashMap<>();
        ids.forEach((table, pairs) -> report.put(table.key(), pairs.entrySet().stream()
                .map(entry -> new IdMapping(entry.getKey(), entry.getValue())).toList()));
        if (bundle.sandboxEgressPolicy() != null && runtime != null) {
            try {
                runtime.json(
                        domain,
                        "domain-config-import",
                        "/v1/egress/policy",
                        "PUT",
                        JSON.parseObject(bundle.sandboxEgressPolicy().toString()),
                        null);
                if (egressWritten != null) egressWritten[0] = true;
            } catch (Exception error) {
                throw new ServiceException("Failed to restore domain sandbox egress policy", error);
            }
        }
        var market = marketImpact(installed, before, marketInputSnapshots(domain, installed), ids,
                Set.copyOf(diff.removedGrantKeys()));
        return new ImportResult(counts, report, impact, skippedRailDefaults, market);
    }

    private void requireNoScheduleReferences(JsonNode snapshot) {
        Set<String> functionIds = snapshot.get(FUNCTION.key()).valueStream().map(row -> row.get("id").textValue())
                .collect(Collectors.toSet());
        if (snapshot.get(ACTION.key()).valueStream().map(row -> row.get("id").textValue()).anyMatch(schedules::referencesAction)
                || schedules.referencedFunctions().stream().anyMatch(functionIds::contains))
            throw new ResponseStatusException(HttpStatus.CONFLICT, EXTERNAL_REFERENCE);
    }

    private Map<java.util.UUID, Map<String, JsonNode>> marketInputSnapshots(String domain,
            List<MarketInstallationStore.Installation> installed) {
        var snapshots = new HashMap<java.util.UUID, Map<String, JsonNode>>();
        JsonNode schema = null;
        for (var installation : installed) {
            var values = new HashMap<String, JsonNode>();
            for (var entry : installation.facts().inputs().entrySet()) {
                var input = entry.getValue();
                if (!domain.equals(input.path("scope").path("domainId").asText())) continue;
                String type = input.path("inputType").asText();
                String id = input.path("id").asText();
                var table = marketInputTable(type);
                if (table != null) {
                    var rows = jdbc.queryForList("SELECT to_jsonb(t)::text FROM " + table.sql()
                            + " t WHERE domain_id = ? AND id = ?", String.class, domain, id);
                    values.put(entry.getKey(), rows.isEmpty() ? null : json.valueToTree(JSON.parseObject(rows.getFirst())));
                } else if (type.equals("OBJECT_TYPE") || type.equals("FIELD")) {
                    if (schema == null) schema = json.valueToTree(admin.getJSONRule(domain));
                    var objectType = type.equals("FIELD") ? input.path("objectType").asText() : id;
                    JsonNode value = null;
                    for (var definition : schema.path("classDef")) {
                        if (!objectType.equals(definition.path("className").asText())) continue;
                        if (type.equals("OBJECT_TYPE")) value = definition;
                        else for (var field : definition.path("attrs")) {
                            if (id.equals(field.path("name").asText())) value = field;
                        }
                        break;
                    }
                    values.put(entry.getKey(), value);
                }
            }
            snapshots.put(installation.instanceId(), values);
        }
        return snapshots;
    }

    private static DomainDataTable marketInputTable(String type) {
        return switch (type) {
            case "ACTION" -> ACTION;
            case "METRIC" -> METRIC_VIEW;
            case "READ_FUNCTION", "WRITE_FUNCTION" -> FUNCTION;
            default -> null;
        };
    }

    private List<MarketImpact> marketImpact(List<MarketInstallationStore.Installation> installed,
            Map<java.util.UUID, Map<String, JsonNode>> before, Map<java.util.UUID, Map<String, JsonNode>> after,
            Map<DomainDataTable, Map<String, String>> ids, Set<MarketInstallationStore.Grant> removedGrants) {
        var impacts = new ArrayList<MarketImpact>();
        for (var record : installed) {
            var inputs = new ArrayList<MarketInputImpact>();
            for (var entry : before.get(record.instanceId()).entrySet()) {
                String key = entry.getKey();
                var input = record.facts().inputs().get(key);
                String target = input.path("id").asText();
                var table = marketInputTable(input.path("inputType").asText());
                String mapped = table == null ? null : ids.getOrDefault(table, Map.of()).get(target);
                if (!Objects.equals(entry.getValue(), after.get(record.instanceId()).get(key))
                        || mapped != null && !target.equals(mapped)) {
                    var points = new ArrayList<String>();
                    input.path("usePoints").forEach(point -> points.add(point.asText()));
                    inputs.add(new MarketInputImpact(key, target, mapped, points));
                }
            }
            var grants = record.facts().grants().stream().filter(removedGrants::contains).toList();
            if (!inputs.isEmpty() || !grants.isEmpty()) impacts.add(new MarketImpact(record.instanceId(), record.facts().id(), inputs, grants));
        }
        return impacts;
    }

    private Map<DomainDataTable, Map<String, String>> mapIds(DomainConfigPackage bundle, String domain) {
        Map<DomainDataTable, Map<String, String>> ids = new EnumMap<>(DomainDataTable.class);
        bundle.tables().forEach((table, rows) -> {
            if (table == DOMAIN_RAIL_DEFAULT || table.keys().size() != 1) return;
            Map<String, String> mapping = new LinkedHashMap<>();
            for (Row row : rows) {
                String id = row.text(table.id());
                String mapped = table == JSON_RULE ? domain : bundle.backup() ? id : UUID.randomUUID().toString();
                mapping.put(id, mapped);
            }
            if (bundle.backup() && table != JSON_RULE && !rows.isEmpty()) {
                String sql = SCOPE + "SELECT " + table.id() + " FROM " + table.sql()
                        + " WHERE " + table.id() + " = ANY (?) AND (" + table.packageWhere() + ") IS NOT TRUE";
                var conflicts = Set.copyOf(jdbc.queryForList(sql, String.class, domain,
                        new org.springframework.jdbc.support.SqlArrayValue("varchar", mapping.keySet().toArray())));
                for (Row row : rows) {
                    if (conflicts.contains(row.text(table.id())))
                        throw row.invalid(table.id() + " is already occupied outside the replacement scope: " + row.text(table.id()));
                }
            }
            ids.put(table, mapping);
        });
        return ids;
    }

    private Map<String, String> restoreMembers(DomainConfigPackage bundle, User actor) {
        Map<String, String> ids = new HashMap<>();
        for (Member member : bundle.members()) {
            try {
                ids.put(member.id(), member.administrator() ? actor.getId()
                        : users.restoreDomainMember(member.loginCode(), member.userName(), actor.getDomainId()));
            } catch (OwnerRefusal refusal) {
                throw invalid("users row " + member.number() + ": " + refusal.getMessage());
            } catch (ServiceException refusal) {
                if (refusal.getCause() != null) throw refusal;
                throw invalid("users row " + member.number() + ": " + refusal.getMessage());
            }
        }
        return ids;
    }

    private static void remapRows(DomainConfigPackage bundle, String domain, Map<DomainDataTable, Map<String, String>> ids,
                                  Map<String, String> memberIds) {
        bundle.tables().forEach((table, rows) -> {
            for (Row row : rows) {
                if (ids.containsKey(table)) remap(row, table.id(), ids.get(table));
                if (table == JSON_RULE && !bundle.backup()) remapInterfaceActionIds(row, ids.get(ACTION));
                if (table.domainColumn() != null) row.values().put(table.domainColumn(), domain);
                REFERENCES.forEach((field, owner) -> remap(row, field, ids.get(owner)));
                if (table.columns.containsKey("parent_id")
                        && !SystemUtils.ROOT_PARENT_ID.equals(row.text("parent_id")))
                    remap(row, "parent_id", ids.get(table));
                if (table.columns.containsKey("source_id"))
                    remap(row, "source_id", ids.get(orgTable(row, "grant_type")));
                if (table.columns.containsKey("target_id"))
                    remap(row, "target_id", ids.get(orgTable(row, "scope_type")));
                remap(row, "user_id", memberIds);
                if (!bundle.backup() && !bundle.sourceDomain().equals(domain)) {
                    remap(row, "created_by", memberIds);
                    remap(row, "reviewed_by", memberIds);
                }
            }
        });
    }

    @SuppressWarnings("unchecked")
    private static void remapInterfaceActionIds(Row row, Map<String, String> actionIds) {
        if (actionIds == null || actionIds.isEmpty()) return;
        Map<String, Object> rule = row.payload("content");
        if (rule == null || !(rule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS) instanceof List<?> implementations))
            return;
        for (Object implementation : implementations) {
            if (!(implementation instanceof Map<?, ?> implementationMap)) continue;
            Object rawMappings = implementationMap.get(OntologyInterfaceRegistry.ACTION_MAPPINGS);
            if (!(rawMappings instanceof Map<?, ?> mappings)) continue;
            for (Map.Entry<?, ?> entry : mappings.entrySet()) {
                Object mapping = entry.getValue();
                if (mapping instanceof String actionId) {
                    String mapped = actionIds.get(actionId);
                    if (mapped != null) ((Map<Object, Object>) mappings).put(entry.getKey(), mapped);
                } else if (mapping instanceof Map<?, ?> mappingObject && mappingObject.get("actionId") instanceof String actionId) {
                    String mapped = actionIds.get(actionId);
                    if (mapped != null) ((Map<Object, Object>) mappingObject).put("actionId", mapped);
                }
            }
        }
    }

    private static void remap(Row row, String field, Map<String, String> ids) {
        String value = ids.get(row.text(field));
        if (value != null) row.values().put(field, value);
    }

    private void deleteReplacedRows(DomainConfigPackage bundle, String domain) {
        for (DomainDataTable table : DELETES) {
            if (bundle.tables().containsKey(table))
                jdbc.update(SCOPE + "DELETE FROM " + table.sql() + " WHERE " + table.packageWhere(), domain);
        }

        for (DomainDataTable table : List.of(SYS_ROLE, SYS_POST)) {
            var ids = bundle.tables().get(table).stream().map(row -> row.text("id")).toArray();
            jdbc.update(DOMAIN_SCOPE + " DELETE FROM " + table.sql() + " WHERE " + table.packageWhere() + " AND NOT (id = ANY (?))",
                    domain, new org.springframework.jdbc.support.SqlArrayValue("varchar", ids));
        }
        for (Row row : bundle.tables().get(SYS_POST)) {
            // Clear grants of the previous policy type before the owner changes it in place.
            String policy = row.text("id");
            Integer type = jdbc.query("SELECT post_type FROM sys_post WHERE domain_id = ? AND id = ?",
                    rs -> rs.next() ? rs.getInt(1) : null, domain, policy);
            if (Objects.equals(type, row.intValue("post_type"))) continue;
            if (Objects.equals(type, PolicyTypes.OBJECT)) policies.restoreObjectGrants(domain, policy, List.of());
            if (Objects.equals(type, PolicyTypes.MANAGEMENT)) policies.restoreManagementOperations(domain, policy, List.of());
        }
    }

    private List<SkippedRailDefault> restoreRailDefaults(DomainConfigPackage bundle, String domain,
            Map<String, Integer> counts) {
        if (!bundle.tables().containsKey(DOMAIN_RAIL_DEFAULT)) return List.of();
        var skipped = new ArrayList<SkippedRailDefault>();
        saveRows(DOMAIN_RAIL_DEFAULT, bundle.tables(), counts, row -> {
            List<RailDefaults.Item> items = row.payload("items");
            if (bundle.sourceDomain().equals(domain)) {
                railDefaults.save(domain, items);
                return;
            }
            var sourceApps = row.node("builtin_applications").valueStream().map(JsonNode::textValue).collect(Collectors.toSet());
            var targetApps = sourceApps.isEmpty() ? Set.<String>of() : Set.copyOf(jdbc.queryForList(BUILTIN_APPLICATIONS, String.class));
            var sourcePresets = new LinkedHashMap<String, String>();
            row.node("preset_agents").properties().forEach(entry -> sourcePresets.put(entry.getKey(), entry.getValue().textValue()));
            var targetPresets = sourcePresets.isEmpty() ? Map.<String, String>of() : railDefaults.presetIds(domain);
            var release = RailDefaults.release(items, sourceApps, sourcePresets, targetApps, targetPresets);
            release.skipped().forEach(item -> skipped.add(new SkippedRailDefault(item.item().kind(), item.item().id(),
                    item.builtin() ? "missing_target" : REASON_NON_MIGRATED_OBJECT_TYPE)));
            railDefaults.save(domain, release.items());
        });
        return List.copyOf(skipped);
    }

    private Map<String, Integer> restoreRows(DomainConfigPackage bundle, String domain, Map<DomainDataTable, Map<String, String>> ids,
                                             Map<String, String> memberIds, Locale locale) {
        var rows = bundle.tables();
        String lang = locale.toLanguageTag();
        Map<String, Integer> counts = new LinkedHashMap<>();
        saveRows(JSON_RULE, rows, counts, row -> {
            Map<String, Object> rule = row.payload("content");
            row.save(() -> { admin.writeJSONRule(rule, domain); return null; });
        });
        boolean remapCoauthors = !bundle.backup() && !bundle.sourceDomain().equals(domain);
        Map<String, Function> savedFunctions = new HashMap<>();
        saveRows(FUNCTION, rows, counts, row -> savedFunctions.put(row.text("id"), saveFunction(row, remapCoauthors ? memberIds : null, lang, locale)));
        saveRows(ACTION, rows, counts, row -> {
            Action action = action(row, savedFunctions);
            if (remapCoauthors && action.getCoauthorIds() != null)
                action.setCoauthorIds(remapMemberIds(action.getCoauthorIds(), memberIds));
            row.save(() -> actions.insertDomainConfig(action, row.text("brief"), row.text("brief_vector"), lang));
        });
        var bindings = rows.get(METRIC_VIEW_BINDING).stream()
                .collect(Collectors.groupingBy(row -> row.text("metric_view_id")));
        counts.put(METRIC_VIEW_BINDING.key(), 0);
        saveRows(METRIC_VIEW, rows, counts, row -> {
            var presets = bindings.getOrDefault(row.text("id"), List.of());
            saveMetric(row, presets, savedFunctions, remapCoauthors ? memberIds : null, lang, locale);
            counts.merge(METRIC_VIEW_BINDING.key(), presets.size(), Integer::sum);
        });
        saveRows(KNOWLEDGEINDEX, rows, counts, row -> {
            var knowledgeRow = knowledge(row);
            row.save(() -> knowledge.insertDomainConfig(knowledgeRow, domain, row.timestamp("modify_time"), row.text("knowledge_vector")));
        });
        Map<String, String> packagePolicyIds = ids.get(SYS_POST).entrySet().stream()
                .collect(Collectors.toMap(Map.Entry::getValue, Map.Entry::getKey));
        saveGroup(SYS_POST, rows, counts, SysPost.class, group -> posts.restorePolicies(domain, group, packagePolicyIds));
        saveGroup(SYS_ROLE, rows, counts, SysRole.class, group -> roles.restoreRoles(domain, group));

        var units = parentFirst(rows.get(SYS_ORG_UNIT));
        for (Row row : units) row.save(() -> organizations.insertDomainConfigUnit(row.entity(SysOrgUnit.class)));
        counts.put(SYS_ORG_UNIT.key(), units.size());
        saveRows(SYS_ORG_MEMBERSHIP, rows, counts, row -> row.save(() -> organizations.insertDomainConfigMembership(row.entity(SysOrgMembership.class))));
        saveRows(SYS_ORG_POSITION, rows, counts, row -> row.save(() -> organizations.insertDomainConfigPosition(row.entity(SysOrgPosition.class))));
        saveRows(SYS_ORG_POSITION_ASSIGNMENT, rows, counts, row -> row.save(() -> organizations.insertDomainConfigAssignment(row.entity(SysOrgPositionAssignment.class))));
        saveRows(SYS_ORG_ROLE_GRANT, rows, counts, row -> row.save(() -> organizations.insertDomainConfigRoleGrant(row.entity(SysOrgRoleGrant.class))));
        saveRows(SYS_ORG_GRANT_SCOPE, rows, counts, row -> row.save(() -> organizations.insertDomainConfigGrantScope(row.entity(SysOrgGrantScope.class))));
        saveRows(SYS_USER_PERMISSION_ATTR, rows, counts, row -> row.save(() -> users.restorePermissionAttribute(row.entity(SysUserPermissionAttr.class), domain)));
        saveRows(SYS_PERMISSION_ATTR_SOURCE, rows, counts, row -> row.save(() -> users.restorePermissionAttributeSource(row.entity(SysPermissionAttrSource.class), domain)));
        saveRows(SYS_DATA_PERMISSION, rows, counts, row -> row.save(() -> permissions.restoreDataPermission(row.entity(SysDataPermission.class), domain)));
        saveGroup(SYS_ROLE_POST_RLT, rows, counts, SysRolePostRlt.class, group -> roles.restoreRolePosts(domain, group));
        saveGroup(SYS_ROLE_USER_RLT, rows, counts, SysRoleUserRlt.class, group -> roles.restoreRoleUsers(domain, group));
        var management = rows.get(MANAGEMENT_POLICY_OPERATION).stream().collect(Collectors.groupingBy(row -> row.text("policy_id")));
        for (Row policy : rows.get(SYS_POST)) {
            if (!Objects.equals(policy.intValue("post_type"), PolicyTypes.MANAGEMENT)) continue;
            var operations = management.getOrDefault(policy.text("id"), List.of());
            policies.restoreManagementOperations(domain, policy.text("id"), operations.stream()
                    .map(row -> row.text("operation_id"))
                    .toList());
        }
        counts.put(MANAGEMENT_POLICY_OPERATION.key(), jdbc.queryForObject(
                "SELECT count(*) FROM management_policy_operation WHERE domain_id = ?", Integer.class, domain));
        return counts;
    }

    private static void saveRows(DomainDataTable table, Map<DomainDataTable, List<Row>> rows, Map<String, Integer> counts, Consumer<Row> save) {
        int count = 0;
        for (Row row : rows.get(table)) {
            save.accept(row);
            count++;
        }
        counts.put(table.key(), count);
    }

    private static <T extends Entity> void saveGroup(DomainDataTable table, Map<DomainDataTable, List<Row>> rows,
            Map<String, Integer> counts, Class<T> type, Consumer<List<T>> save) {
        var group = rows.get(table);
        var entities = group.stream().map(row -> row.entity(type)).toList();
        try {
            save.accept(entities);
        } catch (OwnerFieldRefusal refusal) {
            for (var error : refusal.errors()) {
                var pointer = error.path("field").asText().split("/", 4);
                if (pointer.length >= 3 && "rows".equals(pointer[1]) && pointer[2].matches("[0-9]+")) {
                    Row row = group.get(Integer.parseInt(pointer[2]));
                    throw row.invalid(refusal.code() + ": " + error.path("message").asText());
                }
            }
            throw invalid(table.key() + ": " + refusal.getMessage());
        } catch (ServiceException refusal) {
            if (refusal.getCause() != null || refusal.getMessage() == null) throw refusal;
            throw invalid(table.key() + ": " + refusal.getMessage());
        }
        counts.put(table.key(), entities.size());
    }

    private static List<Row> parentFirst(List<Row> rows) {
        Map<String, List<Row>> children = new HashMap<>();
        var ready = new ArrayDeque<Row>();
        for (Row row : rows) {
            String parent = row.text("parent_id");
            if (parent == null || parent.isEmpty() || SystemUtils.ROOT_PARENT_ID.equals(parent)) ready.add(row);
            else children.computeIfAbsent(parent, key -> new ArrayList<>()).add(row);
        }
        List<Row> ordered = new ArrayList<>();
        while (!ready.isEmpty()) {
            Row row = ready.remove();
            ordered.add(row);
            ready.addAll(children.getOrDefault(row.text("id"), List.of()));
        }
        if (ordered.size() != rows.size()) {
            var byId = rows.stream().collect(Collectors.toMap(row -> row.text("id"), row -> row));
            var visited = ordered.stream().map(row -> row.text("id")).collect(Collectors.toSet());
            Row row = rows.stream().filter(candidate -> !visited.contains(candidate.text("id"))).findFirst().orElseThrow();
            while (visited.add(row.text("id"))) row = byId.get(row.text("parent_id"));
            throw row.invalid("parent_id cannot be ordered because the organization tree contains a cycle");
        }
        return ordered;
    }

    private List<SkippedGrant> restoreGrants(List<GrantRow> grants, String domain,
            Map<DomainDataTable, Map<String, String>> ids, DomainConfigPackage bundle) {
        Map<String, List<AuthorizationPolicies.ValidatedRestoreGrant>> desired = new HashMap<>();
        List<SkippedGrant> skipped = new ArrayList<>();
        for (var input : grants) {
            var source = input.grant();
            var target = source.target();
            String policy = ids.get(SYS_POST).get(source.policyId());
            String key = input.targetTable() == null || input.retained()
                    ? target.id() : ids.get(input.targetTable()).get(target.id());
            var mapped = new ObjectGrant(policy, new ObjectTarget(domain, target.kind(), key), source.verb(), source.scope());
            Row row = input.row();
            row.save(() -> { policies.validateRestoredObjectPolicy(mapped); return null; });
            if (input.retained() && !jdbc.queryForObject(SCOPE + "SELECT EXISTS(SELECT 1 FROM excluded_targets"
                    + " WHERE target_kind = ? AND target_key = ?)", Boolean.class, domain, target.kind().name(), key)) {
                skipped.add(new SkippedGrant(OBJECT_POLICY_GRANT.key(), row.number(), source.policyId(),
                        target.kind(), key, source.verb(), row.node("scope")));
                continue;
            }
            var validated = row.save(() -> policies.prepareObjectGrantRestore(mapped, input.retained()));
            desired.computeIfAbsent(policy, ignored -> new ArrayList<>()).add(validated);
        }
        for (Row policy : bundle.tables().get(SYS_POST)) {
            if (!Objects.equals(policy.intValue("post_type"), PolicyTypes.OBJECT)) continue;
            String id = policy.text("id");
            policies.restoreObjectGrants(domain, id, desired.getOrDefault(id, List.of()));
        }
        return skipped;
    }

    static List<String> remapMemberIds(List<String> ids, Map<String, String> memberIds) {
        if (ids == null || memberIds == null) return ids;
        return ids.stream().filter(Objects::nonNull).map(memberIds::get).filter(Objects::nonNull).distinct().toList();
    }

    private Function saveFunction(Row row, Map<String, String> memberIds, String lang, Locale locale) {
        var input = JSONObject.of("name", row.text("name"), "operation", row.text("operation"),
                "files", row.payload("files"), "logic", row.text("logic"),
                "parameters", row.payload("parameters"),
                "returnDef", row.payload("return_def"),
                "sourceArtifact", row.payload("source_artifact"));
        List<Object> segments = row.payload("code_segments");
        BusinessMeaning meaning = row.payload("business_meaning");
        List<String> coauthors = remapMemberIds(row.payload("coauthor_ids"), memberIds);
        return row.save(() -> {
            try {
                Function function = Function.fromInput(input);
                function.setId(row.text("id"));
                function.setDomainId(row.text("domain_id"));
                function.setDescription(row.text("description"));
                function.setOrigin(row.text("origin"));
                function.setCreatedBy(row.text("created_by"));
                function.setCoauthorIds(coauthors);
                function.setPublished(row.flag("published"));
                function.setCreateTimestamp(row.longValue("create_timestamp"));
                if (segments != null) function.setCodeSegments(new com.alibaba.fastjson2.JSONArray(segments));
                function.setBusinessMeaning(meaning);
                function.setCodeHash(row.text("code_hash"));
                function.setExplanationVersion(row.intValue("explanation_version"));
                function.setExplanationError(row.text("explanation_error"));
                function.setFrozenWriteClasses(row.payload("frozen_write_classes"));
                return functions.insertDomainConfig(function, lang);
            } catch (IllegalArgumentException refusal) {
                if (Function.OPERATION_PRODUCT.equals(row.text("operation"))) {
                    throw invalid("en".equals(locale.getLanguage())
                            ? "This package contains functions registered by product operations. Export it again with the new version."
                            : "包含产品操作登记的函数，请用新版重新导出。");
                }
                if (Function.ORIGIN_SYSTEM.equals(row.text("origin")) || row.payload("source_artifact") != null) {
                    throw row.invalid("en".equals(locale.getLanguage())
                            ? "This package contains system-owned functions. Export it again with the new version."
                            : "包含系统拥有的函数，请用新版重新导出。");
                }
                throw refusal;
            }
        });
    }

    private static Action action(Row row, Map<String, Function> functions) {
        Action action = new Action();
        action.setId(row.text("id"));
        action.setName(row.text("name"));
        action.setDescription(row.text("description"));
        action.setOrigin(row.text("origin"));
        action.setFunction(functions.get(row.text("function_id")));
        action.setStatus(row.text("status"));
        action.setDomainId(row.text("domain_id"));
        action.setSubmissionCriteria(row.payload("submission_criteria"));
        action.setTarget(row.payload("target"));
        action.setCreateTimestamp(row.longValue("create_timestamp"));
        action.setModifyTimestamp(row.longValue("modify_timestamp"));
        action.setCreatedBy(row.text("created_by"));
        action.setReviewedBy(row.text("reviewed_by"));
        action.setApprovalMode(row.text("approval_mode"));
        action.setAdopted(row.flag("adopted"));
        action.setCoauthorIds(row.payload("coauthor_ids"));
        return action;
    }

    private void saveMetric(Row row, List<Row> presets, Map<String, Function> functions,
            Map<String, String> memberIds, String lang, Locale locale) {
        var entries = presets.stream().map(DomainConfigImportService::binding).toList();
        MetricView metric = metric(row, functions, memberIds);
        row.save(() -> {
            try {
                return metrics.insertDomainConfig(metric, row.text("brief"), row.text("brief_vector"), entries, lang);
            } catch (OwnerFieldRefusal refusal) {
                for (var error : refusal.errors()) {
                    var pointer = error.path("field").asText().split("/", 4);
                    if (pointer.length >= 3 && "bindings".equals(pointer[1]) && pointer[2].matches("[0-9]+")) {
                        Row preset = presets.get(Integer.parseInt(pointer[2]));
                        throw preset.invalid(refusal.code() + ": " + error.path("message").asText());
                    }
                }
                throw refusal;
            } catch (OwnerRefusal refusal) {
                if (!"METRIC_VIEW_WORKFLOW_SOURCE".equals(refusal.code())) throw refusal;
                throw new OwnerRefusal(refusal.code(), "en".equals(locale.getLanguage())
                        ? "This package contains workflow-generated metrics. Export it again with the new version."
                        : "包里含工作流生成的指标，请用新版重新导出。");
            }
        });
    }

    private static MetricView metric(Row row, Map<String, Function> functions, Map<String, String> memberIds) {
        var metric = new MetricView();
        metric.setId(row.text("id"));
        metric.setDomainId(row.text("domain_id"));
        metric.setName(row.text("name"));
        metric.setDescription(row.text("description"));
        metric.setOrigin(row.text("origin"));
        metric.setStatus(row.text("status"));
        metric.setCreatedBy(row.text("created_by"));
        metric.setCoauthorIds(remapMemberIds(row.payload("coauthor_ids"), memberIds));
        metric.setReviewedBy(row.text("reviewed_by"));
        metric.setPreviouslyPublished(row.flag("previously_published"));
        metric.setAdopted(row.flag("adopted"));
        metric.setCreateTimestamp(row.longValue("create_timestamp"));
        metric.setModifyTimestamp(row.longValue("modify_timestamp"));
        metric.setFunction(functions.get(row.text("function_id")));
        metric.setOriginQuestion(row.text("origin_question"));
        metric.setOriginCheckResult(row.payload("origin_check_result"));
        metric.setMatchQuestions(questions(row));
        metric.setWorkflowSource(row.payload("workflow_source"));
        return metric;
    }

    private static DomainConfigBinding binding(Row row) {
        var binding = new MetricViewBinding();
        binding.setId(row.text("id"));
        binding.setName(row.text("name"));
        binding.setDescription(row.text("description"));
        binding.setParameters(row.payload("parameters"));
        binding.setMatchQuestions(questions(row));
        return new DomainConfigBinding(binding, row.text("brief"), row.text("brief_vector"));
    }

    private static Set<String> questions(Row row) {
        List<String> values = row.payload("match_questions");
        return values == null ? Set.of() : new LinkedHashSet<>(values);
    }

    private static KnowledgeEntity knowledge(Row row) {
        var knowledge = new KnowledgeEntity();
        knowledge.setKnowledgeID(row.text("knowledge_id"));
        knowledge.setKnowledgeTitle(row.text("knowledge_title"));
        knowledge.setKnowledgeText(row.text("knowledge_text"));
        if (row.intValue("creator_type") == null || row.intValue("status") == null)
            throw row.invalid("creator_type and status must be integers");
        knowledge.setCreatorType(row.intValue("creator_type"));
        knowledge.setStatus(row.intValue("status"));
        knowledge.setKnowledgeTags(row.payload("knowledge_tags"));
        return knowledge;
    }

}
