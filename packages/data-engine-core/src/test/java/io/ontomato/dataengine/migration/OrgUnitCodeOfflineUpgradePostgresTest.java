package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.impl.SysDomainDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgGrantScopeDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgMembershipDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgPositionAssignmentDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgPositionDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgRoleGrantDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysOrgUnitDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.OrganizationSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.OrgUnitCodeUpgrade;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.DefaultApplicationArguments;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.BadSqlGrammarException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * The 4.1.9 upgrade converts permissions offline, before 5.0 first starts, through the 5.0 organization reads, which
 * select each unit's code. A 4.1.9 organization has none, so the upgrade runs the code migration offline first, with
 * the same selection argument, and the first start then skips it.
 *
 * <p>The 4.1.9 database: Sales > East in domain A. u1 is a member of Sales and holds its head position, u2 is a member
 * of East. Sales and its subtree are granted rStaff, the head position rHead.
 */
class OrgUnitCodeOfflineUpgradePostgresTest extends PostgresTestDatabase {
    static final String SELECTION = "20261111-org-unit-code=orgUnitCodeUpgrade";

    /** The offline entry instantiates its application class itself. */
    private static DataSource database;

    @Configuration(proxyBeanMethods = false)
    @EnableScheduling
    @Import(DataEngineMigrationRunner.class)
    @ComponentScan(basePackageClasses = OrgUnitCodeUpgrade.class, useDefaultFilters = false,
            includeFilters = @ComponentScan.Filter(type = FilterType.ASSIGNABLE_TYPE, classes = OrgUnitCodeUpgrade.class))
    static class Application {
        @Bean
        JdbcTemplate jdbcTemplate() {
            return new JdbcTemplate(database);
        }

        @Bean
        TransactionTemplate transactions() {
            return new TransactionTemplate(new DataSourceTransactionManager(database));
        }

        /** The 4.1.9 tables already exist; the JDBC initializer never changes an existing table. */
        @Bean
        Object jdbcInitDb() {
            return new Object();
        }
    }

    @BeforeEach
    void fourPointOneNine() {
        database = dataSource;
        for (Class<? extends Entity> table : List.of(SysOrgUnit.class, SysOrgMembership.class, SysOrgPosition.class,
                SysOrgPositionAssignment.class, SysOrgRoleGrant.class, SysOrgGrantScope.class, SysRole.class,
                SysUser.class, SysDomain.class, SysDomainMembership.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        // The 5.0 table without its code is the 4.1.9 one.
        jdbc.execute("ALTER TABLE sys_org_unit DROP COLUMN code");

        new SysDomainDaoJdbcImpl(jdbc).insert(new SysDomain("A", "A", ""));
        for (String userId : List.of("u1", "u2")) {
            SysUser user = new SysUser();
            user.setId(userId);
            user.setLoginCode(userId);
            user.setUserName(userId);
            user.setActive(1);
            user.setEnable(1);
            new SysUserDaoJdbcImpl(jdbc).insert(user);
            new SysDomainMembershipDaoJdbcImpl(jdbc).insert(SysDomainMembership.builder()
                    .domainId("A").userId(userId).isAdmin(0).build());
        }
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('sales', 'A', '0', 'Sales', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('east', 'A', 'sales', 'East', 0)");
        jdbc.update("INSERT INTO sys_org_membership (id, domain_id, user_id, org_id, locked) VALUES ('m1', 'A', 'u1', 'sales', 0)");
        jdbc.update("INSERT INTO sys_org_membership (id, domain_id, user_id, org_id, locked) VALUES ('m2', 'A', 'u2', 'east', 0)");
        jdbc.update("INSERT INTO sys_org_position (id, domain_id, org_id, name) VALUES ('head', 'A', 'sales', 'Head')");
        jdbc.update("INSERT INTO sys_org_position_assignment (id, domain_id, position_id, user_id) VALUES ('a1', 'A', 'head', 'u1')");
        for (String role : List.of("rStaff", "rHead")) {
            jdbc.update("INSERT INTO sys_role (id, domain_id, role_name) VALUES (?, 'A', ?)", role, role);
        }
        jdbc.update("INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id) "
                + "VALUES ('g1', 'A', 'subtree', 'sales', 'rStaff')");
        jdbc.update("INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id) "
                + "VALUES ('g2', 'A', 'position', 'head', 'rHead')");
    }

    OrganizationSvcImpl organizations() {
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        return new OrganizationSvcImpl(new SysOrgUnitDaoJdbcImpl(jdbc), new SysOrgMembershipDaoJdbcImpl(jdbc),
                new SysOrgPositionDaoJdbcImpl(jdbc), new SysOrgPositionAssignmentDaoJdbcImpl(jdbc),
                new SysOrgRoleGrantDaoJdbcImpl(jdbc), null, new SysOrgGrantScopeDaoJdbcImpl(jdbc),
                new SysUserDaoJdbcImpl(jdbc), new SysRoleDaoJdbcImpl(jdbc),
                new DomainMembershipSvc(new SysDomainMembershipDaoJdbcImpl(jdbc), new SysDomainDaoJdbcImpl(jdbc),
                        new SysUserDaoJdbcImpl(jdbc)), transactions, jdbc);
    }

    Map<String, String> codes() {
        return Map.copyOf(jdbc.query("SELECT id, code FROM sys_org_unit", (row, index) ->
                Map.entry(row.getString("id"), row.getString("code"))).stream()
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue)));
    }

    @Test
    void theOfflineCodeMigrationLetsThePermissionConversionReadTheOrganizationAndTheFirstStartSkipsIt() throws Exception {
        // What the rc.11 rehearsal hit in the permission conversion.
        assertThrows(BadSqlGrammarException.class, () -> organizations().getUserAuthorization("u1", "A"));

        OfflineDataEngineMigration.run(new String[] {Application.class.getName(), SELECTION});

        Map<String, String> codes = codes();
        assertEquals(Set.of("sales", "east"), codes.keySet());
        assertTrue(codes.values().stream().allMatch(code -> code != null && !code.isBlank()), codes.toString());
        assertEquals(2, Set.copyOf(codes.values()).size(), codes.toString());

        var organizations = organizations();
        var authorization = organizations.getUserAuthorization("u1", "A");
        assertEquals(Map.of("rStaff", Set.of("sales"), "rHead", Set.of("sales")), authorization.grantRootsByRole());
        assertEquals(Set.of("sales"), authorization.membershipRoots());
        assertEquals(Set.of("rStaff"), organizations.getUserAuthorization("u2", "A").grantRootsByRole().keySet());
        assertEquals(codes.values().stream().sorted().toList(),
                organizations.codesFromRoots(Set.of("sales"), OrganizationScope.SELF_SUBTREE, "A"));

        // The first start finds the migration recorded and does not run it again.
        var runner = new DataEngineMigrationRunner();
        ReflectionTestUtils.setField(runner, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(runner, "transactions",
                new TransactionTemplate(new DataSourceTransactionManager(dataSource)));
        ReflectionTestUtils.setField(runner, "migrations", List.of(new OrgUnitCodeUpgrade(jdbc) {
            @Override
            public void run() {
                throw new AssertionError("The first start must skip the code migration run offline");
            }
        }));
        runner.run(new DefaultApplicationArguments());
        assertEquals(codes, codes());
    }
}
