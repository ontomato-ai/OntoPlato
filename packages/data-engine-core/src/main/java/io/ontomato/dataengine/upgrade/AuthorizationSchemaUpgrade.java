package io.ontomato.dataengine.upgrade;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.migration.DataEngineMigration;
import lombok.RequiredArgsConstructor;

@Component
@RequiredArgsConstructor
public class AuthorizationSchemaUpgrade implements DataEngineMigration {
    private final JdbcTemplate jdbc;
    private final SysRoleDao roles;
    private final PostSvc policies;
    private final SysRolePostRltDao links;

    @Override
    public String id() {
        return "20261125-object-and-management-policies";
    }

    @Override
    public void run() {

        jdbc.execute("CREATE UNIQUE INDEX IF NOT EXISTS sys_post_domain_id_key ON sys_post (domain_id, id)");
        jdbc.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS sys_role_domain_member_key ON sys_role (domain_id)
                WHERE role_type = %d
                """.formatted(DomainMemberPolicy.ROLE_TYPE));
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS object_policy_grant (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    policy_id varchar(64) NOT NULL,
                    target_kind text NOT NULL,
                    target_key text NOT NULL,
                    verb text NOT NULL,
                    scope jsonb NOT NULL,
                    PRIMARY KEY (domain_id, policy_id, target_kind, target_key, verb, scope),
                    FOREIGN KEY (domain_id, policy_id) REFERENCES sys_post(domain_id, id) ON DELETE CASCADE
                )
                """);
        ensureManagementPolicyGroupTable(jdbc);
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS pending_policy_grant (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    policy_id varchar(64) NOT NULL,
                    source text NOT NULL,
                    change_item_id text NOT NULL,
                    actor_id text NOT NULL,
                    entry_key text NOT NULL,
                    target_kind text NOT NULL,
                    target_key text NOT NULL,
                    verb text NOT NULL,
                    scope jsonb NOT NULL,
                    UNIQUE (domain_id, policy_id, source, change_item_id, entry_key, target_kind, target_key, verb, scope),
                    FOREIGN KEY (domain_id, policy_id) REFERENCES sys_post(domain_id, id) ON DELETE CASCADE
                )
                """);
        jdbc.queryForList("SELECT id FROM sys_domain", String.class)
                .forEach(domainId -> DomainMemberPolicy.create(domainId, roles, policies, links));
    }

    static void ensureManagementPolicyGroupTable(JdbcTemplate jdbc) {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS management_policy_group (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    policy_id varchar(64) NOT NULL,
                    group_id text NOT NULL,
                    access text NOT NULL CHECK (access IN ('READ', 'CHANGE')),
                    PRIMARY KEY (domain_id, policy_id, group_id),
                    FOREIGN KEY (domain_id, policy_id) REFERENCES sys_post(domain_id, id) ON DELETE CASCADE
                )
                """);
        jdbc.execute("DROP TABLE IF EXISTS management_policy_operation");
    }
}
