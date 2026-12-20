package io.ontomato.dataengine.service.sys.impl;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;
import io.ontomato.dataengine.dao.sys.*;
import java.util.Arrays;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Single source of truth for every backend table owned by a domain.
 *
 * <p>Domain configuration export/import uses the subset marked {@code inConfigPackage = true}
 * ({@link #CONFIG_PACKAGE_TABLES}); domain deletion deletes every table in {@link #DOMAIN_DELETE_ORDER}
 * in strict child-before-parent order. Every backend table not listed here must appear in
 * {@link #NON_DOMAIN_TABLES}; the architecture guard test enforces zero omissions.</p>
 */
public enum DomainDataTable {
    // --- Domain configuration package tables ---
    JSON_RULE("id content"),
    FUNCTION("id name origin description operation parameters return_def files code_segments business_meaning code_hash "
            + "explanation_error frozen_write_classes logic class_names domain_id created_by coauthor_ids", "explanation_version", "create_timestamp modify_timestamp", "published", "source_artifact"),
    ACTION("id name description origin function_id status class_names submission_criteria target domain_id "
            + "created_by reviewed_by approval_mode coauthor_ids brief brief_vector",
            "", "create_timestamp modify_timestamp", "adopted", ""),
    METRIC_VIEW("id name origin type function_id description status match_questions class_names domain_id "
            + "origin_check_result origin_question created_by coauthor_ids reviewed_by brief brief_vector",
            "", "create_timestamp modify_timestamp", "adopted previously_published", "workflow_source"),
    METRIC_VIEW_BINDING("id metric_view_id name description match_questions brief brief_vector", "", "", "", "parameters"),
    KNOWLEDGEINDEX("knowledge_id knowledge_title knowledge_text knowledge_tags domain_id knowledge_vector",
            "creator_type status", "", "", "", "modify_time"),
    SYS_POST(SysPost.class),
    SYS_ROLE(SysRole.class),
    SYS_ORG_UNIT(SysOrgUnit.class),
    SYS_ORG_MEMBERSHIP(SysOrgMembership.class),
    SYS_ORG_POSITION(SysOrgPosition.class),
    SYS_ORG_POSITION_ASSIGNMENT(SysOrgPositionAssignment.class),
    SYS_ORG_ROLE_GRANT(SysOrgRoleGrant.class),
    SYS_ORG_GRANT_SCOPE(SysOrgGrantScope.class),
    SYS_USER_PERMISSION_ATTR(SysUserPermissionAttr.class),
    SYS_PERMISSION_ATTR_SOURCE(SysPermissionAttrSource.class),
    SYS_DATA_PERMISSION(SysDataPermission.class),
    MANAGEMENT_POLICY_OPERATION("domain_id policy_id operation_id"),
    OBJECT_POLICY_GRANT("domain_id policy_id target_kind target_key verb", "", "", "", "scope"),
    SYS_ROLE_POST_RLT(SysRolePostRlt.class),
    SYS_ROLE_USER_RLT(SysRoleUserRlt.class),
    DOMAIN_RAIL_DEFAULT("domain_id", "", "", "", "items"),

    // --- Additional backend domain-owned tables (deleted with domain; excluded from config package) ---
    PENDING_POLICY_GRANT,
    SYS_DOMAIN_MEMBERSHIP,
    SYS_API_KEY,
    SYS_APPLICATION,
    APPLICATION_SHARE_LINK,
    MARKET_INSTALLATION,
    DOMAIN_COMPONENT_PACKAGE_MEMBER,
    DOMAIN_COMPONENT_PACKAGE_FILE,
    DOMAIN_COMPONENT_PACKAGE,
    GOVERNED_PRODUCT_REFERENCE,
    GOVERNED_PRODUCT_OBJECT,
    BUSINESS_CONFIG,
    VECTOR_REBUILD_STATE,
    AUDIT_LOG,
    ENTRY_DEPENDENCY_PUBLICATION_CURSOR,
    WORKFLOW_STEP_GRANT,
    WORKFLOW_LEGACY_ACTION_GATE,
    WORKFLOW_EVENT,
    WORKFLOW_VERSION,
    WORKFLOW,
    TRIGGER_RUN,
    TRIGGER_SOURCE_SECRET,
    TRIGGER_DEF,
    PRAXIS_CALLER_REGISTRATION,
    PLATFORM_TASK_CREDENTIAL,
    PLATFORM_TASK_RUN,
    PLATFORM_TASK,
    ACTION_TRIALS,
    DATA_SANDBOX_PROBES,
    DATA_SANDBOXES,
    FUNCTION_REEXPLAIN_JOBS,
    ONTOLOGY_QUERY_JOBS,
    QUERY_RUNTIME_GRANTS,
    ONTOLOGY_AGENT_SETTINGS,
    ONTOLOGY_KNOWLEDGE_SUBMISSIONS,
    ONTOLOGY_PLATFORM_AUTHORING_RUNS,
    ONTOLOGY_GOVERNANCE_WORK,
    ONTOLOGY_GOVERNANCE_WINDOWS,
    ONTOLOGY_GOVERNANCE_RECORDS,
    ONTOLOGY_RETRIEVAL_ARTIFACTS,
    ONTOLOGY_RETRIEVAL_OUTPUTS,
    ONTOLOGY_RETRIEVAL_DELIVERIES,
    ONTOLOGY_GENERATION_TESTS,
    ONTOLOGY_GENERATIONS,
    ONTOLOGY_RETRIEVALS,
    ONTOLOGY_AGENT_RUNS,
    ONTOLOGY_RETRIEVAL_CALLERS,
    ONTOLOGY_AGENT_SESSIONS;

    public static final String TARGET_DOMAIN_CTE = "WITH target_domain AS (SELECT ?::text AS id) ";
    private static final String TARGET_DOMAIN = "(SELECT id FROM target_domain)";
    private static final String PACKAGE_DOMAIN = "(SELECT id FROM package_domain)";

    /** Tables included in domain configuration backup/release packages. */
    public static final List<DomainDataTable> CONFIG_PACKAGE_TABLES = Arrays.stream(values())
            .filter(DomainDataTable::inConfigPackage)
            .toList();

    /** Replacement delete order used during domain configuration package import. */
    public static final List<DomainDataTable> CONFIG_PACKAGE_DELETES = List.of(
            SYS_DATA_PERMISSION, SYS_ROLE_POST_RLT, SYS_ROLE_USER_RLT, SYS_USER_PERMISSION_ATTR, SYS_PERMISSION_ATTR_SOURCE,
            SYS_ORG_GRANT_SCOPE,
            SYS_ORG_ROLE_GRANT, SYS_ORG_POSITION_ASSIGNMENT, SYS_ORG_POSITION, SYS_ORG_MEMBERSHIP, SYS_ORG_UNIT,
            KNOWLEDGEINDEX, METRIC_VIEW_BINDING, METRIC_VIEW, ACTION, FUNCTION, JSON_RULE, DOMAIN_RAIL_DEFAULT);

    /** Full domain deletion order covering every backend domain-owned table, child before parent. */
    public static final List<DomainDataTable> DOMAIN_DELETE_ORDER = List.of(
            // Authorization, policies, roles, organization, and membership
            PENDING_POLICY_GRANT,
            OBJECT_POLICY_GRANT,
            MANAGEMENT_POLICY_OPERATION,
            SYS_DATA_PERMISSION,
            SYS_ROLE_POST_RLT,
            SYS_ROLE_USER_RLT,
            SYS_USER_PERMISSION_ATTR,
            SYS_PERMISSION_ATTR_SOURCE,
            SYS_ORG_GRANT_SCOPE,
            SYS_ORG_ROLE_GRANT,
            SYS_ORG_POSITION_ASSIGNMENT,
            SYS_ORG_POSITION,
            SYS_ORG_MEMBERSHIP,
            SYS_ORG_UNIT,
            SYS_POST,
            SYS_ROLE,
            SYS_API_KEY,
            SYS_DOMAIN_MEMBERSHIP,
            // Applications and entry dependency publication state
            MARKET_INSTALLATION,
            ENTRY_DEPENDENCY_PUBLICATION_CURSOR,
            APPLICATION_SHARE_LINK,
            SYS_APPLICATION,
            DOMAIN_COMPONENT_PACKAGE_MEMBER,
            DOMAIN_COMPONENT_PACKAGE_FILE,
            DOMAIN_COMPONENT_PACKAGE,
            GOVERNED_PRODUCT_REFERENCE,
            GOVERNED_PRODUCT_OBJECT,
            // Schedules and triggers (including optional legacy staging tables)
            TRIGGER_RUN,
            TRIGGER_SOURCE_SECRET,
            TRIGGER_DEF,
            PLATFORM_TASK_RUN,
            PLATFORM_TASK,
            PLATFORM_TASK_CREDENTIAL,
            // Workflows
            PRAXIS_CALLER_REGISTRATION,
            WORKFLOW_STEP_GRANT,
            WORKFLOW_LEGACY_ACTION_GATE,
            WORKFLOW_EVENT,
            WORKFLOW_VERSION,
            WORKFLOW,
            // Ontology agents, retrieval, generation, and knowledge governance
            ONTOLOGY_GOVERNANCE_WORK,
            ONTOLOGY_GOVERNANCE_WINDOWS,
            ONTOLOGY_GOVERNANCE_RECORDS,
            ONTOLOGY_RETRIEVAL_ARTIFACTS,
            ONTOLOGY_RETRIEVAL_OUTPUTS,
            ONTOLOGY_RETRIEVAL_DELIVERIES,
            ONTOLOGY_GENERATION_TESTS,
            ONTOLOGY_GENERATIONS,
            ONTOLOGY_RETRIEVALS,
            ONTOLOGY_AGENT_RUNS,
            ONTOLOGY_RETRIEVAL_CALLERS,
            ONTOLOGY_AGENT_SESSIONS,
            ONTOLOGY_KNOWLEDGE_SUBMISSIONS,
            ONTOLOGY_PLATFORM_AUTHORING_RUNS,
            ONTOLOGY_AGENT_SETTINGS,
            // Execution jobs, grants, trials, and sandboxes
            FUNCTION_REEXPLAIN_JOBS,
            ONTOLOGY_QUERY_JOBS,
            QUERY_RUNTIME_GRANTS,
            ACTION_TRIALS,
            DATA_SANDBOX_PROBES,
            DATA_SANDBOXES,
            // Core ontology assets, vectors, audit log, and domain configuration
            KNOWLEDGEINDEX,
            METRIC_VIEW_BINDING,
            METRIC_VIEW,
            ACTION,
            FUNCTION,
            AUDIT_LOG,
            VECTOR_REBUILD_STATE,
            JSON_RULE,
            BUSINESS_CONFIG,
            DOMAIN_RAIL_DEFAULT);

    /** Backend tables explicitly outside per-domain child deletion (root, global, event/queue, ephemeral, diagnostic logs). */
    public static final Set<String> NON_DOMAIN_TABLES = Set.of(
            "sys_domain",
            "sys_user",
            "sys_sa_token_kv",
            "sys_site_appearance",
            "sys_platform_event",
            "sys_domain_cleanup_pending",
            "sys_identity_plugin_sync_run",
            "platform_deployment_identity",
            "data_engine_migration",
            "builtin_entry_dependency_baseline",
            "platform_component_package",
            "platform_component_package_member",
            "session_registry",
            "check_v2",
            "executed_query_lineage",
            "ontology_service_log",
            "ontology_service_log_cleanup");

    static {
        if (DOMAIN_DELETE_ORDER.size() != values().length || Set.copyOf(DOMAIN_DELETE_ORDER).size() != values().length) {
            throw new IllegalStateException("DOMAIN_DELETE_ORDER must list every DomainDataTable constant exactly once");
        }
    }

    final boolean inConfigPackage;
    final TableDesc entity;
    final Map<String, Class<?>> columns;

    DomainDataTable() {
        this.inConfigPackage = false;
        this.entity = null;
        this.columns = Map.of();
    }

    DomainDataTable(Class<? extends Entity> type) {
        this.inConfigPackage = true;
        this.entity = AbsJdbcBaseDao.get(type);
        this.columns = DomainConfigPackage.columns(entity);
    }

    DomainDataTable(String text) {
        this(text, "", "", "", "");
    }

    DomainDataTable(String text, String integers, String longs, String flags, String objects) {
        this(text, integers, longs, flags, objects, "");
    }

    DomainDataTable(String text, String integers, String longs, String flags, String objects, String dates) {
        this.inConfigPackage = true;
        this.entity = null;
        this.columns = new LinkedHashMap<>();
        addColumns(text, String.class);
        addColumns(integers, Integer.class);
        addColumns(longs, Long.class);
        addColumns(flags, Boolean.class);
        addColumns(objects, JsonNode.class);
        addColumns(dates, Date.class);
    }

    private void addColumns(String names, Class<?> type) {
        if (!names.isEmpty()) {
            for (String name : names.split(" ")) columns.put(name, type);
        }
    }

    public boolean inConfigPackage() {
        return inConfigPackage;
    }

    public String key() {
        return name().toLowerCase(Locale.ROOT);
    }

    public String sql() {
        return "\"" + key() + "\"";
    }

    String domainColumn() {
        if (this == JSON_RULE || this == BUSINESS_CONFIG) return "id";
        return columns.containsKey("domain_id") ? "domain_id" : null;
    }

    String id() {
        return switch (this) {
            case KNOWLEDGEINDEX -> "knowledge_id";
            case DOMAIN_RAIL_DEFAULT -> "domain_id";
            default -> "id";
        };
    }

    List<String> keys() {
        return switch (this) {
            case MANAGEMENT_POLICY_OPERATION -> List.of("policy_id", "operation_id");
            case OBJECT_POLICY_GRANT -> List.of("policy_id", "target_kind", "target_key", "verb", "scope");
            default -> List.of(id());
        };
    }

    /** Predicate scoped to {@code package_domain} for domain configuration export/import. */
    String packageWhere() {
        return switch (this) {
            case JSON_RULE -> "id = " + PACKAGE_DOMAIN;
            case METRIC_VIEW -> "domain_id = " + PACKAGE_DOMAIN + " AND id NOT IN (SELECT id FROM excluded_metrics)";
            case ACTION -> "domain_id = " + PACKAGE_DOMAIN + " AND id NOT IN (SELECT id FROM system_actions)";
            case FUNCTION -> "domain_id = " + PACKAGE_DOMAIN + " AND id NOT IN (SELECT id FROM excluded_functions)";
            case METRIC_VIEW_BINDING -> "metric_view_id IN (SELECT id FROM metric_view WHERE " + METRIC_VIEW.packageWhere() + ")";
            case SYS_DATA_PERMISSION -> "post_id IN (SELECT id FROM sys_post WHERE domain_id = " + PACKAGE_DOMAIN + ")";
            case SYS_ROLE_POST_RLT, SYS_ROLE_USER_RLT ->
                    "role_id IN (SELECT id FROM sys_role WHERE domain_id = " + PACKAGE_DOMAIN + ")";
            default -> "domain_id = " + PACKAGE_DOMAIN;
        };
    }

    /** Full-domain predicate scoped to {@code target_domain} for complete domain deletion. */
    public String domainWhere() {
        return switch (this) {
            case JSON_RULE, BUSINESS_CONFIG -> "id = " + TARGET_DOMAIN;
            case METRIC_VIEW_BINDING ->
                    "metric_view_id IN (SELECT id FROM metric_view WHERE domain_id = " + TARGET_DOMAIN + ")";
            case SYS_DATA_PERMISSION ->
                    "post_id IN (SELECT id FROM sys_post WHERE domain_id = " + TARGET_DOMAIN + ")";
            case SYS_ROLE_POST_RLT, SYS_ROLE_USER_RLT ->
                    "role_id IN (SELECT id FROM sys_role WHERE domain_id = " + TARGET_DOMAIN + ")";
            case TRIGGER_RUN, TRIGGER_SOURCE_SECRET ->
                    "task_id IN (SELECT id FROM trigger_def WHERE domain_id = " + TARGET_DOMAIN + ")";
            case PLATFORM_TASK_RUN ->
                    "task_id IN (SELECT id FROM platform_task WHERE domain_id = " + TARGET_DOMAIN + ")";
            case ONTOLOGY_GOVERNANCE_WORK ->
                    "run_id IN (SELECT w.run_id FROM ontology_governance_windows w "
                            + "JOIN ontology_governance_records r ON r.id = w.record_id "
                            + "WHERE r.domain_id = " + TARGET_DOMAIN + ")";
            case ONTOLOGY_GOVERNANCE_WINDOWS ->
                    "record_id IN (SELECT id FROM ontology_governance_records WHERE domain_id = " + TARGET_DOMAIN + ")";
            case ONTOLOGY_RETRIEVAL_ARTIFACTS ->
                    "run_id IN (SELECT r.id FROM ontology_agent_runs r "
                            + "WHERE r.session_id IN (SELECT id FROM ontology_agent_sessions WHERE domain_id = " + TARGET_DOMAIN + ") "
                            + "OR r.caller_id IN (SELECT id FROM ontology_retrieval_callers WHERE domain_id = " + TARGET_DOMAIN + ")) "
                            + "OR output_id IN (SELECT o.id FROM ontology_retrieval_outputs o "
                            + "JOIN ontology_agent_runs r ON r.id = o.run_id "
                            + "WHERE r.session_id IN (SELECT id FROM ontology_agent_sessions WHERE domain_id = " + TARGET_DOMAIN + ") "
                            + "OR r.caller_id IN (SELECT id FROM ontology_retrieval_callers WHERE domain_id = " + TARGET_DOMAIN + "))";
            case ONTOLOGY_RETRIEVAL_OUTPUTS, ONTOLOGY_RETRIEVAL_DELIVERIES,
                    ONTOLOGY_GENERATION_TESTS, ONTOLOGY_GENERATIONS ->
                    "run_id IN (SELECT r.id FROM ontology_agent_runs r "
                            + "WHERE r.session_id IN (SELECT id FROM ontology_agent_sessions WHERE domain_id = " + TARGET_DOMAIN + ") "
                            + "OR r.caller_id IN (SELECT id FROM ontology_retrieval_callers WHERE domain_id = " + TARGET_DOMAIN + "))";
            case ONTOLOGY_RETRIEVALS ->
                    "id IN (SELECT id FROM ontology_agent_sessions WHERE domain_id = " + TARGET_DOMAIN + ")";
            case ONTOLOGY_AGENT_RUNS ->
                    "session_id IN (SELECT id FROM ontology_agent_sessions WHERE domain_id = " + TARGET_DOMAIN + ") "
                            + "OR caller_id IN (SELECT id FROM ontology_retrieval_callers WHERE domain_id = " + TARGET_DOMAIN + ")";
            default -> "domain_id = " + TARGET_DOMAIN;
        };
    }

    public String domainDeleteSql() {
        return TARGET_DOMAIN_CTE + "DELETE FROM " + sql() + " WHERE " + domainWhere();
    }
}
