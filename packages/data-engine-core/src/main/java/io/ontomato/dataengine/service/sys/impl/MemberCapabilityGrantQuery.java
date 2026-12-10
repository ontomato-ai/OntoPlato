package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.WorkflowDirectoryEntry;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery.RoleName;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@DependsOn("authorizationSchemaUpgrade")
public class MemberCapabilityGrantQuery {
    /** One grant, named the way an operator reads it rather than the way it is stored. */
    public record Grant(
            String roleId,
            /** The domain role's display name (role_name), also used by workflow steps. */
            String roleCode,
            String capabilityKind,
            String capabilityId,
            String capabilityVersion,
            /** The workflow that activated this grant; null when granted directly. */
            String workflowId,
            /** The workflow revision that activated this grant; null when granted directly. */
            String activatedByWorkflowVersion, Integer stepNo, GrantScope scope, boolean inForce) {}

    public record WorkflowStepLink(String roleId, String roleCode, String workflowId, int stepNo,
                            String activatedByWorkflowVersion, GrantScope scope) {}

    public record WorkflowStepLinks(List<WorkflowStepLink> links, List<WorkflowDirectoryEntry> workflows) {}

    /** Distinct grant role IDs, and how many are not present in the current domain's role directory. */
    public record RoleCounts(long total, long outsideDirectory) {}

    private static final String DIRECT_ROLE_GRANTS = """
            FROM object_policy_grant g
            JOIN sys_post p ON p.id = g.policy_id AND p.domain_id = g.domain_id AND p.post_type = ?
            JOIN sys_role_post_rlt rp ON rp.post_id = p.id
            JOIN sys_role r ON r.id = rp.role_id AND r.domain_id = p.domain_id
            WHERE g.domain_id = ? AND g.target_kind = 'ACTION' AND g.verb = 'EXECUTE'
            """;

    private record RoleActionGrant(String roleId, String actionId, GrantScope scope) {}

    private final JdbcTemplate jdbc;
    private final WorkflowStepGrantDao stepGrants;
    private final SysRoleDao roleDao;

    public MemberCapabilityGrantQuery(JdbcTemplate jdbc, WorkflowStepGrantDao stepGrants, SysRoleDao roleDao) {
        this.jdbc = jdbc;
        this.stepGrants = stepGrants;
        this.roleDao = roleDao;
    }

    public List<Grant> grantsInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return List.of();
        var direct = jdbc.query("SELECT DISTINCT r.id AS role_id, g.target_key, g.scope " + DIRECT_ROLE_GRANTS,
                (row, index) -> new RoleActionGrant(row.getString("role_id"), row.getString("target_key"),
                        JSON.parseObject(row.getString("scope"), GrantScope.class)), PolicyTypes.OBJECT, domainId);
        var steps = stepGrants.inDomain(domainId);
        if (direct.isEmpty() && steps.isEmpty()) return List.of();

        Map<String, String> roleCodes = new HashMap<>();
        for (SysRole role : roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build())) {
            roleCodes.put(role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()));
        }

        List<Grant> grants = new ArrayList<>(direct.size() + steps.size());
        for (var row : direct) {
            grants.add(new Grant(row.roleId(), roleCodes.get(row.roleId()), MemberCapabilityGrantLookup.ACTION,
                    row.actionId(), null, null, null, null, row.scope(), true));
        }
        for (var entry : steps) {
            var row = entry.grant();
            grants.add(new Grant(row.roleId(), roleCodes.get(row.roleId()), MemberCapabilityGrantLookup.ACTION,
                    row.actionId(), null, row.workflowId(), String.valueOf(row.activeVersion()),
                    row.stepNo(), row.scope(), entry.inForce()));
        }
        return grants;
    }

    public List<RoleName> grantRoleNamesInDomain(String domainId, Set<String> roleIds) {
        if (roleIds.isEmpty()) return List.of();
        return jdbc.query("""
                SELECT grant_roles.role_id, directory.role_name, directory.role_type
                FROM (
                    SELECT r.id AS role_id %s AND r.id = ANY (?)
                    UNION
                    SELECT role_id FROM workflow_step_grant WHERE domain_id = ? AND role_id = ANY (?)
                ) grant_roles
                LEFT JOIN sys_role directory ON directory.id = grant_roles.role_id AND directory.domain_id = ?
                """.formatted(DIRECT_ROLE_GRANTS), statement -> {
            var ids = statement.getConnection().createArrayOf("varchar", roleIds.toArray());
            statement.setInt(1, PolicyTypes.OBJECT);
            statement.setString(2, domainId);
            statement.setArray(3, ids);
            statement.setString(4, domainId);
            statement.setArray(5, ids);
            statement.setString(6, domainId);
        }, (row, index) -> new RoleName(
                row.getString("role_id"),
                DomainMemberPolicy.displayName(
                        DomainMemberPolicy.isReservedRoleType(row.getObject("role_type", Integer.class)),
                        row.getString("role_name"))));
    }

    public WorkflowStepLinks workflowStepLinks(String domainId, String centerId, boolean outgoing) {
        var steps = stepGrants.inForceSteps(domainId, centerId, outgoing);
        var roleIds = steps.stream().map(WorkflowStepGrantDao.InForceStep::roleId).collect(Collectors.toSet());
        var names = new HashMap<String, String>();
        for (var role : roleDao.getByIds(roleIds)) {
            if (domainId.equals(role.getDomainId())) {
                names.put(role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()));
            }
        }
        var links = steps.stream().map(step -> new WorkflowStepLink(step.roleId(), names.get(step.roleId()),
                step.workflow().id(), step.stepNo(), step.workflow().version().toString(), step.scope())).toList();
        List<WorkflowDirectoryEntry> workflows = outgoing
                ? steps.stream().map(WorkflowStepGrantDao.InForceStep::workflow).distinct().toList() : List.of();
        return new WorkflowStepLinks(links, workflows);
    }

    public RoleCounts countRolesInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return new RoleCounts(0, 0);
        // A recorded step grant still names a role even when the revision is no longer in force or the role was deleted.
        return jdbc.queryForObject("""
                SELECT COUNT(*) AS total, COUNT(*) - COUNT(directory.id) AS outside_directory
                FROM (
                    SELECT r.id AS role_id %s
                    UNION
                    SELECT role_id FROM workflow_step_grant WHERE domain_id = ?
                ) grant_roles
                LEFT JOIN sys_role directory ON directory.id = grant_roles.role_id AND directory.domain_id = ?
                """.formatted(DIRECT_ROLE_GRANTS), (row, index) ->
                    new RoleCounts(row.getLong("total"), row.getLong("outside_directory")), PolicyTypes.OBJECT, domainId, domainId, domainId);
    }
}
