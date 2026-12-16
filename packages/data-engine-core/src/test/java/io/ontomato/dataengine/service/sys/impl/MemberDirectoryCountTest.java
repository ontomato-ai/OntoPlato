package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory.PolicyDataPermission;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import java.util.List;
import java.util.UUID;
import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class MemberDirectoryCountTest {
    private final JdbcTemplate jdbc = database();

    @Test
    void subjectsCountDistinctMembersWithAnAccountWithoutResolvingRoles() {
        jdbc.execute("CREATE TABLE sys_user (id VARCHAR PRIMARY KEY, active INTEGER)");
        jdbc.execute("CREATE TABLE sys_domain_membership (user_id VARCHAR, domain_id VARCHAR)");
        jdbc.update("INSERT INTO sys_user VALUES ('alice', 1), ('disabled', 0), ('bob', 1), ('nonmember', 1)");
        jdbc.update("""
                INSERT INTO sys_domain_membership VALUES
                    ('alice', 'A'), ('alice', 'A'), ('disabled', 'A'), ('deleted', 'A'), ('bob', 'B')
                """);
        var users = mock(SysUserDao.class);
        var permissions = mock(UserPermissionSvc.class);
        var memberships = new SysDomainMembershipDaoJdbcImpl(jdbc);
        var subjects = new MemberSubjectDirectory(memberships, users, permissions);

        assertEquals(2, subjects.countInDomain("A"));
        assertEquals(1, subjects.countInDomain("B"));
        assertEquals(1, memberships.countMembersWithAccount("A", true));
        verifyNoInteractions(users, permissions);
    }

    @Test
    void policiesCountAllThreeTypesInTheirOwnDomain() {
        jdbc.execute("CREATE TABLE sys_post (id VARCHAR PRIMARY KEY, domain_id VARCHAR, post_type INTEGER, full_data INTEGER)");
        jdbc.update("INSERT INTO sys_post VALUES ('management', 'A', ?, 0), ('object', 'A', ?, 0), ('data', 'A', ?, 0), ('full-data', 'A', ?, 1), ('other', 'B', ?, 0)",
                PolicyTypes.MANAGEMENT, PolicyTypes.OBJECT, PolicyTypes.BUSINESS_DATA, PolicyTypes.BUSINESS_DATA, PolicyTypes.MANAGEMENT);
        jdbc.execute("CREATE TABLE sys_data_permission (post_id VARCHAR, class_name VARCHAR)");
        jdbc.update("INSERT INTO sys_data_permission VALUES ('data', 'Order'), ('full-data', 'HiddenFull'), ('object', 'Hidden'), ('management', 'Hidden'), ('other', 'Foreign')");
        var policies = new MemberPermissionPolicyDirectory(jdbc, new DomainMemberPolicy(jdbc));

        assertEquals(List.of(new PolicyDataPermission("data", "Order")), policies.listPolicyDataPermissions("A"));
        assertEquals(4, policies.countInDomain("A"));
        assertEquals(1, policies.countInDomain("B"));
    }

    private static JdbcTemplate database() {
        var dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:directory-counts-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        return new JdbcTemplate(dataSource);
    }
}
