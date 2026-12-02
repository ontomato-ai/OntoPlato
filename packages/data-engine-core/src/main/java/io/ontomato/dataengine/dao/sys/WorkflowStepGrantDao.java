package io.ontomato.dataengine.dao.sys;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.WorkflowDirectoryEntry;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class WorkflowStepGrantDao {
    public record Entry(WorkflowStepGrant grant, boolean inForce) {}
    public record InForceStep(WorkflowDirectoryEntry workflow, String roleId, int stepNo, GrantScope scope) {}

    private static final String GRANT_ROWS = """
            FROM workflow_step_grant g
            LEFT JOIN workflow w ON w.domain_id = g.domain_id AND w.id = g.workflow_id
                AND w.version = g.active_version AND w.status = 'ACTIVE'
            WHERE g.domain_id = ?
            """;
    private static final String SELECT = "SELECT g.*, w.id IS NOT NULL AS in_force\n" + GRANT_ROWS;
    private static final String IN_FORCE_STEPS = GRANT_ROWS
            + " AND w.id IS NOT NULL AND g.step_no <> 0 AND TRIM(g.role_id) <> '' AND TRIM(g.workflow_id) <> ''";

    private final JdbcTemplate jdbc;

    public WorkflowStepGrantDao(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public void insert(WorkflowStepGrant grant) {
        jdbc.update("""
                INSERT INTO workflow_step_grant (domain_id, workflow_id, active_version, step_no, role_id, action_id, scope)
                VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
                """, grant.domainId(), grant.workflowId(), grant.activeVersion(), grant.stepNo(),
                grant.roleId(), grant.actionId(), JSON.toJSONString(grant.scope()));
    }

    public List<Entry> inDomain(String domainId) {
        return jdbc.query(SELECT, WorkflowStepGrantDao::map, domainId);
    }

    public List<Entry> forAction(String domainId, String actionId) {
        return jdbc.query(SELECT + " AND g.action_id = ?", WorkflowStepGrantDao::map, domainId, actionId);
    }

    public List<Entry> forActiveVersion(String domainId, String workflowId, int version) {
        return jdbc.query(SELECT + " AND g.workflow_id = ? AND g.active_version = ? AND w.id IS NOT NULL",
                WorkflowStepGrantDao::map, domainId, workflowId, version);
    }

    public List<InForceStep> inForceSteps(String domainId, String centerId, boolean outgoing) {
        var center = outgoing ? " AND TRIM(g.role_id) = ?" : " AND TRIM(g.workflow_id) = ?";
        // Read the current directory row in the verified domain from the same join that establishes the grant is in force.
        return jdbc.query("SELECT w.id, w.name, w.status, w.version, g.role_id, g.step_no, g.scope\n" + IN_FORCE_STEPS + center,
                (row, index) -> new InForceStep(
                        new WorkflowDirectoryEntry(row.getString("id"), row.getString("name"),
                                row.getString("status"), row.getInt("version")),
                        row.getString("role_id"), row.getInt("step_no"),
                        JSON.parseObject(row.getString("scope"), GrantScope.class)), domainId, centerId);
    }

    /** Unattributed old rows closed the legacy API gate without granting any authority. */
    public boolean closesLegacyActionGate(String domainId, String actionId) {
        return jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM workflow_legacy_action_gate WHERE domain_id = ? AND action_id = ?)
                """, Boolean.class, domainId, actionId);
    }

    public void revokeVersion(String domainId, String workflowId, int version) {
        jdbc.update("DELETE FROM workflow_step_grant WHERE domain_id = ? AND workflow_id = ? AND active_version = ?",
                domainId, workflowId, version);
        jdbc.update("""
                DELETE FROM workflow_legacy_action_gate WHERE domain_id = ? AND workflow_id = ? AND workflow_version = ?
                """, domainId, workflowId, String.valueOf(version));
    }

    public void revokeWorkflow(String domainId, String workflowId) {
        jdbc.update("DELETE FROM workflow_step_grant WHERE domain_id = ? AND workflow_id = ?", domainId, workflowId);
        jdbc.update("DELETE FROM workflow_legacy_action_gate WHERE domain_id = ? AND workflow_id = ?", domainId, workflowId);
    }

    private static Entry map(ResultSet row, int index) throws SQLException {
        var grant = new WorkflowStepGrant(row.getString("domain_id"), row.getString("workflow_id"),
                row.getInt("active_version"), row.getInt("step_no"), row.getString("role_id"),
                row.getString("action_id"), JSON.parseObject(row.getString("scope"), GrantScope.class));
        return new Entry(grant, row.getBoolean("in_force"));
    }
}
