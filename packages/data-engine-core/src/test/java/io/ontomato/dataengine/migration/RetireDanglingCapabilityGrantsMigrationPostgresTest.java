package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.assertEquals;

import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

class RetireDanglingCapabilityGrantsMigrationPostgresTest extends PostgresTestDatabase {
    @Test
    void retiresDanglingCapabilityGrantsWhilePreservingLiveAndNonCapabilityGrants() {
        jdbc.execute("""
                CREATE TABLE object_policy_grant (
                    domain_id varchar(64) NOT NULL,
                    policy_id varchar(64) NOT NULL,
                    target_kind text NOT NULL,
                    target_key text NOT NULL,
                    verb text NOT NULL,
                    scope jsonb NOT NULL
                );
                CREATE TABLE action (id varchar(64) PRIMARY KEY, domain_id varchar(64) NOT NULL);
                CREATE TABLE metric_view (id varchar(64) PRIMARY KEY, domain_id varchar(64) NOT NULL, scope text DEFAULT 'domain');
                CREATE TABLE function (id varchar(64) PRIMARY KEY, domain_id varchar(64) NOT NULL, operation varchar(32) NOT NULL, scope text DEFAULT 'domain');
                CREATE TABLE workflow (id varchar(64) PRIMARY KEY, domain_id varchar(64) NOT NULL);
                CREATE TABLE trigger_def (id text PRIMARY KEY, domain_id text NOT NULL);
                """);

        jdbc.update("INSERT INTO action VALUES ('act-live', 'd1'), ('act-other-domain', 'd2')");
        jdbc.update("INSERT INTO metric_view VALUES ('m-live', 'd1')");
        jdbc.update("INSERT INTO function VALUES ('fn-read-live', 'd1', ?), ('fn-write-live', 'd1', ?)",
                Function.OPERATION_READ, Function.OPERATION_WRITE);
        jdbc.update("INSERT INTO workflow VALUES ('wf-live', 'd1')");
        jdbc.update("INSERT INTO trigger_def VALUES ('trig-live', 'd1')");

        // Live capability grants (must remain).
        insertGrant("d1", "p1", "ACTION", "act-live", "EXECUTE");
        insertGrant("d1", "p1", "METRIC", "m-live", "USE");
        insertGrant("d1", "p1", "READ_FUNCTION", "fn-read-live", "USE");
        insertGrant("d1", "p1", "WRITE_FUNCTION", "fn-write-live", "EDIT");
        insertGrant("d1", "p1", "WORKFLOW", "wf-live", "EDIT");
        insertGrant("d1", "p1", "TRIGGER", "trig-live", "USE");
        // Non-capability grant (must remain untouched).
        insertGrant("d1", "p1", "ENTRY", "home/home", "ENTER");

        // Dangling capability grants (must be retired).
        insertGrant("d1", "p1", "ACTION", "act-deleted", "EXECUTE");
        insertGrant("d1", "p1", "ACTION", "act-other-domain", "EXECUTE");
        insertGrant("d1", "p1", "METRIC", "m-deleted", "USE");
        insertGrant("d1", "p1", "READ_FUNCTION", "fn-read-deleted", "USE");
        insertGrant("d1", "p1", "READ_FUNCTION", "fn-write-live", "USE");
        insertGrant("d1", "p1", "WRITE_FUNCTION", "fn-write-deleted", "EDIT");
        insertGrant("d1", "p1", "WORKFLOW", "wf-deleted", "EDIT");
        insertGrant("d1", "p1", "TRIGGER", "trig-deleted", "USE");

        runMigration();

        Set<String> remaining = Set.copyOf(jdbc.queryForList(
                "SELECT target_kind || ':' || target_key FROM object_policy_grant", String.class));
        assertEquals(Set.of(
                "ACTION:act-live",
                "METRIC:m-live",
                "READ_FUNCTION:fn-read-live",
                "WRITE_FUNCTION:fn-write-live",
                "WORKFLOW:wf-live",
                "TRIGGER:trig-live",
                "ENTRY:home/home"), remaining);
        assertEquals(1, jdbc.queryForObject(
                "SELECT count(*) FROM data_engine_migration WHERE id = ?",
                Integer.class, RetireDanglingCapabilityGrantsMigration.ID));
    }

    private void insertGrant(String domain, String policy, String kind, String key, String verb) {
        jdbc.update("INSERT INTO object_policy_grant VALUES (?, ?, ?, ?, ?, '{}'::jsonb)",
                domain, policy, kind, key, verb);
    }

    private void runMigration() {
        var runner = wire(new DataEngineMigrationRunner());
        ReflectionTestUtils.setField(runner, "transactions",
                new TransactionTemplate(new DataSourceTransactionManager(dataSource)));
        runner.runSelected(List.of(new DataEngineMigrationRunner.Selection(
                RetireDanglingCapabilityGrantsMigration.ID,
                () -> new RetireDanglingCapabilityGrantsMigration(jdbc))));
    }
}
