package io.ontomato.dataengine.upgrade;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.migration.DataEngineMigrationRunner;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

class DefaultUserRoleReadOperationsMigrationPostgresTest extends PostgresTestDatabase {
    @Test
    void backfillsMissingUserReadOperationsWithoutMutatingSharedPoliciesOrRevokedGroups() {
        jdbc.execute("""
                CREATE TABLE sys_role (
                    id varchar(64) PRIMARY KEY,
                    domain_id varchar(64) NOT NULL,
                    role_name varchar(128) NOT NULL,
                    role_type int NOT NULL
                );
                CREATE TABLE sys_post (
                    id varchar(64) PRIMARY KEY,
                    domain_id varchar(64) NOT NULL,
                    post_type int NOT NULL,
                    post_name varchar(255) NOT NULL
                );
                CREATE TABLE sys_role_post_rlt (
                    role_id varchar(64) NOT NULL,
                    post_id varchar(64) NOT NULL,
                    post_type int NOT NULL
                );
                CREATE TABLE object_policy_grant (
                    domain_id varchar(64) NOT NULL,
                    policy_id varchar(64) NOT NULL,
                    target_kind text NOT NULL,
                    target_key text NOT NULL,
                    verb text NOT NULL,
                    scope jsonb NOT NULL
                );
                CREATE TABLE management_policy_operation (
                    domain_id varchar(64) NOT NULL,
                    policy_id varchar(64) NOT NULL,
                    operation_id varchar(128) NOT NULL,
                    PRIMARY KEY (domain_id, policy_id, operation_id)
                );
                """);

        // Domain 1: default user role has ontology + knowledge entries and no management policy.
        jdbc.update("INSERT INTO sys_role VALUES ('r-user-d1', 'd1', 'user', 0), ('r-custom-d1', 'd1', 'analyst', 0)");
        jdbc.update("INSERT INTO sys_post VALUES ('p-obj-d1', 'd1', ?, 'Application entries (User)')", PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-user-d1', 'p-obj-d1', ?)", PolicyTypes.OBJECT);
        insertEntry("d1", "p-obj-d1", "ontology/ontology-playground");
        insertEntry("d1", "p-obj-d1", "ontology/business-knowledge");

        // Domain 2: default user role has ontology + skills entries, plus a shared management policy with skills.library.read.
        jdbc.update("INSERT INTO sys_role VALUES ('r-user-d2', 'd2', 'user', 0), ('r-other-d2', 'd2', 'other', 0)");
        jdbc.update("INSERT INTO sys_post VALUES ('p-obj-d2', 'd2', ?, 'Application entries (User)')", PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_post VALUES ('p-shared-d2', 'd2', ?, 'Shared Reads')", PolicyTypes.MANAGEMENT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-user-d2', 'p-obj-d2', ?)", PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-user-d2', 'p-shared-d2', ?), ('r-other-d2', 'p-shared-d2', ?)",
                PolicyTypes.MANAGEMENT, PolicyTypes.MANAGEMENT);
        insertEntry("d2", "p-obj-d2", "ontology/ontology-playground");
        insertEntry("d2", "p-obj-d2", "ontology/ontology-skills");
        jdbc.update("INSERT INTO management_policy_operation VALUES ('d2', 'p-shared-d2', 'skills.library.read')");

        // Domain 3: admin revoked all ontology/mcp/skill entries, leaving only browser/browser-data.
        jdbc.update("INSERT INTO sys_role VALUES ('r-user-d3', 'd3', 'user', 0)");
        jdbc.update("INSERT INTO sys_post VALUES ('p-obj-d3', 'd3', ?, 'Application entries (User)')", PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-user-d3', 'p-obj-d3', ?)", PolicyTypes.OBJECT);
        insertEntry("d3", "p-obj-d3", "browser/browser-data");

        var sequence = new AtomicInteger();
        var postSvc = mock(PostSvc.class);
        when(postSvc.createPresetPolicy(any(SysPost.class))).thenAnswer(invocation -> {
            SysPost post = invocation.getArgument(0);
            String id = "p-created-" + sequence.incrementAndGet();
            jdbc.update("INSERT INTO sys_post VALUES (?, ?, ?, ?)", id, post.getDomainId(), post.getPostType(), post.getPostName());
            return id;
        });
        var roleLinks = mock(SysRolePostRltDao.class);
        when(roleLinks.insert(any(SysRolePostRlt.class))).thenAnswer(invocation -> {
            SysRolePostRlt link = invocation.getArgument(0);
            jdbc.update("INSERT INTO sys_role_post_rlt VALUES (?, ?, ?)", link.getRoleId(), link.getPostId(), link.getPostType());
            return "link-" + sequence.incrementAndGet();
        });
        var store = new JdbcAuthorizationStore(jdbc, new DomainMemberPolicy(jdbc));
        var entryPolicies = new ApplicationEntryPolicies(null, store, postSvc, roleLinks, null, null);

        runMigration(entryPolicies);

        assertEquals(Set.of("ontology-model.read", "business-knowledge.read"),
                roleManagementOperations("d1", "r-user-d1"));
        assertEquals(Set.of("ontology-model.read", "skills.library.read"),
                roleManagementOperations("d2", "r-user-d2"));
        // The shared policy linked to r-other-d2 must not be mutated.
        assertEquals(Set.of("skills.library.read"),
                roleManagementOperations("d2", "r-other-d2"));
        assertEquals(Set.of(), roleManagementOperations("d3", "r-user-d3"));
        assertEquals(1, jdbc.queryForObject(
                "SELECT count(*) FROM data_engine_migration WHERE id = ?",
                Integer.class, DefaultUserRoleReadOperationsMigration.ID));
    }

    private void insertEntry(String domain, String policy, String entryKey) {
        jdbc.update("INSERT INTO object_policy_grant VALUES (?, ?, 'ENTRY', ?, 'ENTER', '{}'::jsonb)",
                domain, policy, entryKey);
    }

    private Set<String> roleManagementOperations(String domain, String roleId) {
        return Set.copyOf(jdbc.queryForList("""
                SELECT m.operation_id
                FROM sys_role_post_rlt rp
                JOIN management_policy_operation m ON m.domain_id = ? AND m.policy_id = rp.post_id
                WHERE rp.role_id = ? AND rp.post_type = ?
                """, String.class, domain, roleId, PolicyTypes.MANAGEMENT));
    }

    private void runMigration(ApplicationEntryPolicies entryPolicies) {
        var runner = wire(new DataEngineMigrationRunner());
        ReflectionTestUtils.setField(runner, "transactions",
                new TransactionTemplate(new DataSourceTransactionManager(dataSource)));
        ReflectionTestUtils.setField(runner, "migrations",
                List.of(new DefaultUserRoleReadOperationsMigration(jdbc, entryPolicies)));
        runner.run(null);
    }
}
