package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.*;
import io.ontomato.dataengine.test.InMemoryDao;

/** Global deletion through the real user, membership, role and organization services. */
class GlobalAccountDeletionTest {

    @Test
    void disabledAccountIsDeletedGlobally() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        f.login("superAdmin", null);
        f.userSvc.setGlobalUserEnabled("alice", false);
        f.userSvc.deleteGlobalByIds(Set.of("alice"));
        assertNull(f.userDao.getById("alice"));
        assertTrue(f.memberDao.queryList(CSysDomainMembership.builder().userIdEqual("alice").build()).isEmpty());
    }

    /**
     * On H2 with a real transaction manager: a failure after every domain was cleaned but before the account row is
     * deleted restores the account and both domains, so the next attempt still finds the person in domain A.
     */
    @Test
    void failedGlobalDeletionLeavesTheAccountWhole() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:global-delete-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1;LOCK_TIMEOUT=10000");
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        for (Class<? extends Entity> table : List.of(SysUser.class, SysDomainMembership.class, SysRole.class,
                SysRoleUserRlt.class, SysRolePostRlt.class, SysPost.class, SysOrgUnit.class, SysOrgMembership.class,
                SysOrgPosition.class, SysOrgPositionAssignment.class, SysOrgRoleGrant.class, SysOrgGrantScope.class,
                SysUserPermissionAttr.class, SysApiKey.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        io.ontomato.dataengine.test.EmptyLockTables.createPersonalTables(jdbc);
        SysUserDao realUsers = new SysUserDaoJdbcImpl(jdbc);
        SysDomainMembershipDao memberDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        DomainMembershipSvc memberships = new DomainMembershipSvc(memberDao,
                new InMemoryDao<>(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", ""))).proxy(SysDomainDao.class),
                realUsers);
        realUsers.insert(DomainIdentityContractTest.account("alice"));
        SysRoleDao roleDao = new SysRoleDaoJdbcImpl(jdbc);
        SysRoleUserRltDao roleUsers = new SysRoleUserRltDaoJdbcImpl(jdbc);
        SysUserPermissionAttrDao attrs = new SysUserPermissionAttrDaoJdbcImpl(jdbc);
        SysOrgMembershipDao orgMembers = new SysOrgMembershipDaoJdbcImpl(jdbc);
        for (String domain : List.of("A", "B")) {
            memberships.add("alice", domain, false);
            SysRole role = new SysRole(); role.setId("role-" + domain); role.setRoleName(role.getId());
            role.setDomainId(domain); role.setRoleType(0); roleDao.insert(role);
            roleUsers.insert(SysRoleUserRlt.builder().id("rlt-" + domain).userId("alice").roleId(role.getId()).build());
            orgMembers.insert(SysOrgMembership.builder().id("om-" + domain).domainId(domain).userId("alice")
                    .orgId("org-" + domain).locked(1).build());
            attrs.insert(SysUserPermissionAttr.builder().id("attr-" + domain).domainId(domain).userId("alice")
                    .attrName("region").attrValue(domain).build());
        }
        OrganizationSvcImpl organization = new OrganizationSvcImpl(new SysOrgUnitDaoJdbcImpl(jdbc), orgMembers,
                new SysOrgPositionDaoJdbcImpl(jdbc), new SysOrgPositionAssignmentDaoJdbcImpl(jdbc),
                new SysOrgRoleGrantDaoJdbcImpl(jdbc), attrs, new SysOrgGrantScopeDaoJdbcImpl(jdbc), realUsers, roleDao,
                memberships, transactions, jdbc);
        RoleSvcImpl roles = new RoleSvcImpl(realUsers, roleDao, roleUsers, new SysRolePostRltDaoJdbcImpl(jdbc),
                new SysPostDaoJdbcImpl(jdbc), new SysOrgRoleGrantDaoJdbcImpl(jdbc), memberships, memberDao);
        SysUserDao failingDelete = (SysUserDao) Proxy.newProxyInstance(SysUserDao.class.getClassLoader(),
                new Class<?>[] {SysUserDao.class}, (proxy, method, args) -> {
                    if (method.getName().equals("deleteByIds")) throw new IllegalStateException("injected failure");
                    try {
                        return method.invoke(realUsers, args);
                    } catch (InvocationTargetException error) {
                        throw error.getCause();
                    }
                });
        UserSvcImpl failing = new UserSvcImpl(failingDelete, roles, attrs, organization, memberships, memberDao, new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());
        String rows = "SELECT (SELECT COUNT(*) FROM sys_user WHERE id = 'alice') || '/'"
                + " || (SELECT COUNT(*) FROM sys_domain_membership WHERE user_id = 'alice') || '/'"
                + " || (SELECT COUNT(*) FROM sys_role_user_rlt WHERE user_id = 'alice') || '/'"
                + " || (SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'alice') || '/'"
                + " || (SELECT COUNT(*) FROM sys_user_permission_attr WHERE user_id = 'alice')";
        var personalTables = List.of("governed_product_object", "metric_view", "function");
        for (String table : personalTables) {
            jdbc.update("INSERT INTO " + table + " VALUES ('A','alice','personal'), ('B','alice','personal'),"
                    + " ('A','alice','domain'), ('A','other','personal'), ('outside','alice','personal')");
        }
        assertEquals("1/2/2/2/2", jdbc.queryForObject(rows, String.class));

        assertThrows(IllegalStateException.class, () -> failing.deleteGlobalAccounts(Set.of("alice")));
        assertEquals("1/2/2/2/2", jdbc.queryForObject(rows, String.class), "nothing of either domain is lost");
        assertNotNull(memberships.get("alice", "A"));
        for (String table : personalTables) assertEquals(5, jdbc.queryForObject("SELECT COUNT(*) FROM " + table, Integer.class));

        new UserSvcImpl(realUsers, roles, attrs, organization, memberships, memberDao, new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources())
                .deleteGlobalAccounts(Set.of("alice"));
        assertEquals("0/0/0/0/0", jdbc.queryForObject(rows, String.class));
        for (String table : personalTables) assertEquals(2, jdbc.queryForObject("SELECT COUNT(*) FROM " + table, Integer.class));
    }

    /**
     * Proves batch global account deletion acquires domain membership locks via {@link DomainMembershipSvc#lockMembers}
     * and serializes cleanly with {@link OrganizationSvcImpl#lockDomainForDirectorySync} without deadlocking.
     */
    @Test
    void batchGlobalAccountDeletionSerializesWithDirectorySyncLock() throws Exception {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:global-delete-lock-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1;LOCK_TIMEOUT=10000");
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        for (Class<? extends Entity> table : List.of(SysDomain.class, SysUser.class, SysDomainMembership.class,
                SysRole.class, SysRoleUserRlt.class, SysRolePostRlt.class, SysPost.class, SysOrgUnit.class,
                SysOrgMembership.class, SysOrgPosition.class, SysOrgPositionAssignment.class, SysOrgRoleGrant.class,
                SysOrgGrantScope.class, SysUserPermissionAttr.class, SysApiKey.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        io.ontomato.dataengine.test.EmptyLockTables.createPersonalTables(jdbc);
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('A', 'A')");
        SysUserDao realUsers = new SysUserDaoJdbcImpl(jdbc);
        SysDomainMembershipDao memberDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        DomainMembershipSvc memberships = new DomainMembershipSvc(memberDao, new SysDomainDaoJdbcImpl(jdbc), realUsers);
        realUsers.insert(DomainIdentityContractTest.account("u1"));
        realUsers.insert(DomainIdentityContractTest.account("u2"));
        memberships.add("u1", "A", false);
        memberships.add("u2", "A", false);

        SysRoleDao roleDao = new SysRoleDaoJdbcImpl(jdbc);
        SysRoleUserRltDao roleUsers = new SysRoleUserRltDaoJdbcImpl(jdbc);
        SysUserPermissionAttrDao attrs = new SysUserPermissionAttrDaoJdbcImpl(jdbc);
        SysOrgMembershipDao orgMembers = new SysOrgMembershipDaoJdbcImpl(jdbc);
        OrganizationSvcImpl organization = new OrganizationSvcImpl(new SysOrgUnitDaoJdbcImpl(jdbc), orgMembers,
                new SysOrgPositionDaoJdbcImpl(jdbc), new SysOrgPositionAssignmentDaoJdbcImpl(jdbc),
                new SysOrgRoleGrantDaoJdbcImpl(jdbc), attrs, new SysOrgGrantScopeDaoJdbcImpl(jdbc), realUsers, roleDao,
                memberships, transactions, jdbc);
        RoleSvcImpl roles = new RoleSvcImpl(realUsers, roleDao, roleUsers, new SysRolePostRltDaoJdbcImpl(jdbc),
                new SysPostDaoJdbcImpl(jdbc), new SysOrgRoleGrantDaoJdbcImpl(jdbc), memberships, memberDao);
        UserSvcImpl userSvc = new UserSvcImpl(realUsers, roles, attrs, organization, memberships, memberDao,
                new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(),
                org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());

        CountDownLatch syncLocked = new CountDownLatch(1);
        CountDownLatch releaseSync = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> syncTx = threads.submit(() -> transactions.executeWithoutResult(status -> {
                organization.lockDomainForDirectorySync("A");
                syncLocked.countDown();
                try {
                    assertTrue(releaseSync.await(10, TimeUnit.SECONDS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new AssertionError(e);
                }
            }));
            assertTrue(syncLocked.await(10, TimeUnit.SECONDS));

            Set<String> reverseIds = new LinkedHashSet<>(List.of("u2", "u1"));
            Future<?> batchDelete = threads.submit(() -> userSvc.deleteGlobalAccounts(reverseIds));
            assertThrows(TimeoutException.class, () -> batchDelete.get(300, TimeUnit.MILLISECONDS));

            releaseSync.countDown();
            syncTx.get(10, TimeUnit.SECONDS);
            batchDelete.get(10, TimeUnit.SECONDS);
        } finally {
            releaseSync.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM sys_user WHERE id IN ('u1', 'u2')", Integer.class));
        assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM sys_domain_membership WHERE domain_id = 'A'", Integer.class));
    }
}
