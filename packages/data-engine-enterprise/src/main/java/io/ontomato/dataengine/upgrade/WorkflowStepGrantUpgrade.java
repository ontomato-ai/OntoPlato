package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public record WorkflowStepGrantUpgrade(JdbcTemplate jdbc) implements DataEngineMigration {
    @Override public String id() { return "20261125-workflow-step-grants"; }

    @Override public void run() {
        jdbc.execute("""
                CREATE TABLE workflow_step_grant (
                    domain_id VARCHAR(64) NOT NULL,
                    workflow_id VARCHAR(64) NOT NULL,
                    active_version INTEGER NOT NULL,
                    step_no INTEGER NOT NULL,
                    role_id VARCHAR(64) NOT NULL,
                    action_id VARCHAR(64) NOT NULL,
                    scope TEXT NOT NULL,
                    PRIMARY KEY (domain_id, workflow_id, active_version, step_no, role_id)
                )
                """);
        jdbc.execute("CREATE INDEX idx_workflow_step_grant_action ON workflow_step_grant (domain_id, action_id)");
        jdbc.execute("""
                CREATE TABLE workflow_legacy_action_gate (
                    domain_id VARCHAR(64),
                    workflow_id VARCHAR(64) NOT NULL,
                    workflow_version VARCHAR(64),
                    action_id VARCHAR(64)
                )
                """);
    }
}
