package io.ontomato.dataengine.upgrade;

import java.util.List;
import java.util.Map;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScopeDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * One-time upgrade of a 4.0.0/4.0.1 database to the current organization and row permission structure. Sites are
 * updated by replacing the image without a data step, so this runs once at startup, after the JDBC tables exist
 * (the initializer creates missing tables with every column but never changes an existing one) and before requests
 * are served.
 *
 * <p>Pending while sys_org_membership still has the 4.0 column primary_org; a new installation never has it. In one
 * transaction it
 * <ol>
 * <li>stops if any position assignment belongs to someone who is not a member of the position's organization,
 * because only members may hold positions and such data needs a person to decide;</li>
 * <li>shares the organization data of its organization and descendants with the holders of each position the 4.0
 * rule made a manager root (a position role links, within the same domain, a data policy with the switch on in
 * sys_post_managed_org_rows), which is what the switch did, and renames that table to its _migrated backup;
 * organization role grants keep their recipients and roles;</li>
 * <li>gives each organization tree the grant a new tree starts with ({@link SysOrgGrantScope#preset}): the members of
 * each root and its descendants see the organization-granted rows of the descendants of their own organizations;
 * 4.0 had no such sharing, so after the upgrade members of upper organizations see more rows;</li>
 * <li>copies every row condition into sys_data_permission_row_rules_migrated and rewrites it to the current syntax
 * with the same effect: a {@code {"source":"principal","attribute":…}} object value becomes
 * {@code "{{principal.<attribute>}}"} ({@code =} becomes {@code in}, as 4.0 compared against the user's values),
 * the built-in {@code id/name} become {@code {{account.id}}/{{account.userName}}} ({@code in} as a one-element list),
 * literal text that would now read as a reference or escape ("{{", a backslash before {, } or \) is escaped, and an
 * {@code escape} key, which 4.0 saved but never read, is removed;</li>
 * <li>adds the membership lock column, leaving every membership unlocked, and drops primary_org, which keeps every
 * membership as an equal one and marks the upgrade complete.</li>
 * </ol>
 * A reference under another operator or a malformed object value stops the upgrade. Any failure rolls the whole step
 * back and stops startup. See deploy/upgrade/docs/v4.0-organization-permissions.md on the release-v4.1.0 branch.
 */
@Slf4j
@Component
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class OrganizationPermissionUpgrade implements InitializingBean {

    static final String ROW_RULES_BACKUP = "sys_data_permission_row_rules_migrated";
    private static final Map<String, String> BUILTIN_TO_ACCOUNT = Map.of("id", "id", "name", "userName");

    private final JdbcTemplate jdbcTemplate;
    private final SysOrgGrantScopeDao scopeDao;
    private final TransactionTemplate transactions;

    @Override
    public void afterPropertiesSet() {
        upgrade();
    }

    /** Returns the number of rewritten row conditions, or -1 when there was nothing pending. */
    int upgrade() {
        return transactions.execute(status -> {
            if (jdbcTemplate.queryForObject("""
                    SELECT COUNT(*) FROM information_schema.columns WHERE LOWER(table_name) = 'sys_org_membership'
                    AND LOWER(column_name) = 'primary_org' AND LOWER(table_schema) = LOWER(CURRENT_SCHEMA)""",
                    Integer.class) == 0) {
                return -1;
            }
            List<String> outsiders = jdbcTemplate.queryForList("""
                    SELECT a.domain_id || ' / ' || p.name || ' (' || p.id || ') / ' || a.user_id
                    FROM sys_org_position_assignment a
                    JOIN sys_org_position p ON p.id = a.position_id
                    WHERE NOT EXISTS (SELECT 1 FROM sys_org_membership m
                        WHERE m.domain_id = a.domain_id AND m.org_id = p.org_id AND m.user_id = a.user_id)
                    ORDER BY 1
                    """, String.class);
            if (!outsiders.isEmpty()) {
                throw new IllegalStateException("Organization upgrade stopped, nothing was changed: " + outsiders.size()
                        + " position assignments belong to people who are not members of the position's organization "
                        + "(domain / position / user): " + outsiders
                        + ". Add each person to the organization or end the assignment in 4.0, then start again.");
            }

            // Every 4.0 database has the switch table: its DAO was a Spring bean, and the initializer creates the
            // table of every DAO.
            List<SysOrgGrantScope> scopes = jdbcTemplate.queryForList("""
                    SELECT DISTINCT p.domain_id, p.id, p.org_id
                    FROM sys_org_position p
                    JOIN sys_org_role_grant g ON g.grant_type = 'position' AND g.source_id = p.id
                        AND g.domain_id = p.domain_id
                    JOIN sys_role r ON r.id = g.role_id AND r.domain_id = p.domain_id
                    JOIN sys_role_post_rlt rp ON rp.role_id = r.id AND rp.post_type = 2
                    JOIN sys_post s ON s.id = rp.post_id AND s.domain_id = p.domain_id AND s.post_type = 2
                    JOIN sys_post_managed_org_rows m ON m.post_id = s.id AND m.domain_id = p.domain_id
                    """).stream().map(position -> SysOrgGrantScope.builder()
                    .domainId((String) position.get("domain_id"))
                    .grantType(SysOrgRoleGrant.POSITION).sourceId((String) position.get("id"))
                    .scopeType(SysOrgRoleGrant.SUBTREE).targetId((String) position.get("org_id")).build()).toList();
            if (!scopes.isEmpty()) scopeDao.insertBatch(scopes);
            jdbcTemplate.execute("ALTER TABLE sys_post_managed_org_rows RENAME TO sys_post_managed_org_rows_migrated");
            List<SysOrgGrantScope> presets = jdbcTemplate.queryForList(
                    "SELECT domain_id, id FROM sys_org_unit WHERE parent_id = ?", SystemUtils.ROOT_PARENT_ID).stream()
                    .map(root -> SysOrgGrantScope.preset((String) root.get("domain_id"), (String) root.get("id")))
                    .toList();
            if (!presets.isEmpty()) scopeDao.insertBatch(presets);

            jdbcTemplate.execute("CREATE TABLE " + ROW_RULES_BACKUP
                    + " AS SELECT id, permission FROM sys_data_permission WHERE data_type = 1");
            List<Map<String, Object>> rows = jdbcTemplate.queryForList(
                    "SELECT id, permission FROM sys_data_permission WHERE data_type = 1");
            int rewritten = 0;
            for (Map<String, Object> row : rows) {
                String id = String.valueOf(row.get("id"));
                JSONObject rule;
                try {
                    rule = JSON.parseObject((String) row.get("permission"));
                } catch (Exception error) {
                    throw new IllegalStateException("Row condition upgrade stopped, nothing was changed: row rule "
                            + id + " is not JSON", error);
                }
                if (rule == null || !rewrite(rule, id)) continue;
                jdbcTemplate.update("UPDATE sys_data_permission SET permission = ? WHERE id = ?",
                        JSON.toJSONString(rule), row.get("id"));
                rewritten++;
            }

            jdbcTemplate.execute("ALTER TABLE sys_org_membership ADD COLUMN locked INTEGER");
            jdbcTemplate.update("UPDATE sys_org_membership SET locked = 0");
            jdbcTemplate.execute("ALTER TABLE sys_org_membership DROP COLUMN primary_org");
            log.info("Organization permission upgrade complete: {} positions share their organization subtree; {} "
                    + "organization trees have the preset grant; {} of {} row conditions rewritten (originals in {}); "
                    + "memberships are equal and unlocked.",
                    scopes.size(), presets.size(), rewritten, rows.size(), ROW_RULES_BACKUP);
            return rewritten;
        });
    }

    /** Rewrites one stored condition in place; returns whether anything changed. */
    static boolean rewrite(JSONObject node, String ruleId) {
        boolean changed = false;
        for (String branch : List.of("and", "or", "not")) {
            if (!(node.get(branch) instanceof JSONArray children)) continue;
            for (Object child : children) {
                if (child instanceof JSONObject childNode) changed |= rewrite(childNode, ruleId);
            }
        }
        if (node.containsKey("escape")) {
            node.remove("escape");
            changed = true;
        }
        Object value = node.get("value");
        if (value instanceof JSONObject reference) {
            moveReference(node, reference, ruleId);
            return true;
        }
        if (value instanceof String text) {
            String escaped = ParameterizedRowPermissionSvc.literal(text);
            node.put("value", escaped);
            return changed || !escaped.equals(text);
        }
        if (value instanceof JSONArray items) {
            for (int i = 0; i < items.size(); i++) {
                if (!(items.get(i) instanceof String text)) continue;
                String escaped = ParameterizedRowPermissionSvc.literal(text);
                items.set(i, escaped);
                changed |= !escaped.equals(text);
            }
        }
        return changed;
    }

    private static void moveReference(JSONObject node, JSONObject reference, String ruleId) {
        String attribute = reference.get("attribute") instanceof String a ? a : null;
        // As 4.0 read a reference: the principal source and a non-blank attribute; other keys carried no meaning.
        if (attribute == null || attribute.isBlank()
                || !ParameterizedRowPermissionSvc.CUSTOM_SOURCE.equals(reference.get("source"))) {
            throw new IllegalStateException("Row condition upgrade stopped, nothing was changed: row rule " + ruleId
                    + " has an object value that is not a 4.0 user attribute reference: " + reference);
        }
        boolean account = BUILTIN_TO_ACCOUNT.containsKey(attribute);
        String text = account
                ? ParameterizedRowPermissionSvc.reference(ParameterizedRowPermissionSvc.ACCOUNT_SOURCE,
                        BUILTIN_TO_ACCOUNT.get(attribute))
                : ParameterizedRowPermissionSvc.reference(ParameterizedRowPermissionSvc.CUSTOM_SOURCE, attribute);
        String operator = node.getString("operator");
        if ("=".equals(operator)) {
            if (!account) node.put("operator", "in");
            node.put("value", text);
        } else if ("in".equals(operator)) {
            node.put("value", account ? JSONArray.of(text) : text);
        } else {
            throw new IllegalStateException("Row condition upgrade stopped, nothing was changed: row rule " + ruleId
                    + " references a user attribute with operator " + operator + ", which 4.0 never accepted; "
                    + "correct the rule in 4.0 and start again");
        }
    }
}
