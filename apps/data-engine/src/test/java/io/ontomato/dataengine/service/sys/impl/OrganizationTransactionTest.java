package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;

import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.*;
import io.ontomato.dataengine.service.OntologyNeighborFacts.Link;
import io.ontomato.dataengine.service.OntologyNeighborFacts.Name;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.GrantInstance;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.MemberRelation;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.PositionInstance;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.UnitInstance;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc.PositionDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.UserMemberships;
import io.ontomato.dataengine.test.InMemoryDao;

/**
 * Organization writes against a real JDBC transaction manager, using the
 * production DAOs over an isolated in-memory H2 database in PostgreSQL mode.
 */
class OrganizationTransactionTest {

    JdbcTemplate jdbc;
    TransactionTemplate transactions;
    final InMemoryDao<SysUser> users = new InMemoryDao<>(List.of());
    final InMemoryDao<SysRole> roles = new InMemoryDao<>(List.of());
    DomainMembershipSvc domainMembership;

    @BeforeEach
    void database() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:org-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1;LOCK_TIMEOUT=10000");
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        for (Class<? extends Entity> table : List.of(SysOrgUnit.class, SysOrgMembership.class, SysOrgPosition.class,
                SysOrgPositionAssignment.class, SysOrgRoleGrant.class, SysOrgGrantScope.class,
                SysDomainMembership.class, SysDomain.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        domainMembership = new DomainMembershipSvc(
                new SysDomainMembershipDaoJdbcImpl(jdbc),
                new InMemoryDao<>(List.of(new SysDomain("A", "A", ""))).proxy(SysDomainDao.class),
                users.proxy(SysUserDao.class));
        for (String user : List.of("u1", "u2")) {
            users.records().add(DomainIdentityContractTest.account(user));
            domainMembership.add(user, "A", false);
        }
        SysRole role = new SysRole(); role.setId("r1"); role.setRoleName("r1"); role.setDomainId("A"); role.setRoleType(0);
        roles.records().add(role);
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('A', 'A')");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('sales', 'A', '0', 'Sales', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('ops', 'A', 'sales', 'Ops', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('west', 'A', 'sales', 'West', 1)");
    }

    /** The organization service over real DAOs; failOn names one DAO method that throws instead of writing. */
    OrganizationSvcImpl organization(Class<?> failingDao, String failingMethod) {
        return new OrganizationSvcImpl(
                dao(new SysOrgUnitDaoJdbcImpl(jdbc), SysOrgUnitDao.class, failingDao, failingMethod),
                dao(new SysOrgMembershipDaoJdbcImpl(jdbc), SysOrgMembershipDao.class, failingDao, failingMethod),
                dao(new SysOrgPositionDaoJdbcImpl(jdbc), SysOrgPositionDao.class, failingDao, failingMethod),
                dao(new SysOrgPositionAssignmentDaoJdbcImpl(jdbc), SysOrgPositionAssignmentDao.class, failingDao, failingMethod),
                dao(new SysOrgRoleGrantDaoJdbcImpl(jdbc), SysOrgRoleGrantDao.class, failingDao, failingMethod),
                new InMemoryDao<SysUserPermissionAttr>(List.of()).proxy(SysUserPermissionAttrDao.class),
                dao(new SysOrgGrantScopeDaoJdbcImpl(jdbc), SysOrgGrantScopeDao.class, failingDao, failingMethod),
                users.proxy(SysUserDao.class), roles.proxy(SysRoleDao.class), domainMembership, transactions, jdbc);
    }

    /** The organization service whose first call of one DAO method pauses there until released. */
    OrganizationSvcImpl pausing(Class<?> daoType, String method, CountDownLatch paused, CountDownLatch resume) {
        AtomicBoolean first = new AtomicBoolean(true);
        Object real = daoType == SysOrgMembershipDao.class ? new SysOrgMembershipDaoJdbcImpl(jdbc)
                : daoType == SysOrgUnitDao.class ? new SysOrgUnitDaoJdbcImpl(jdbc)
                : daoType == SysOrgRoleGrantDao.class ? new SysOrgRoleGrantDaoJdbcImpl(jdbc)
                : new SysOrgPositionAssignmentDaoJdbcImpl(jdbc);
        Object pausingDao = Proxy.newProxyInstance(daoType.getClassLoader(), new Class<?>[] { daoType }, (proxy, m, args) -> {
            if (m.getName().equals(method) && first.compareAndSet(true, false)) {
                paused.countDown();
                assertTrue(resume.await(10, TimeUnit.SECONDS));
            }
            try {
                return m.invoke(real, args);
            } catch (InvocationTargetException error) {
                throw error.getCause();
            }
        });
        return new OrganizationSvcImpl(
                daoType == SysOrgUnitDao.class ? (SysOrgUnitDao) pausingDao : new SysOrgUnitDaoJdbcImpl(jdbc),
                daoType == SysOrgMembershipDao.class ? (SysOrgMembershipDao) pausingDao : new SysOrgMembershipDaoJdbcImpl(jdbc),
                new SysOrgPositionDaoJdbcImpl(jdbc),
                daoType == SysOrgPositionAssignmentDao.class ? (SysOrgPositionAssignmentDao) pausingDao
                        : new SysOrgPositionAssignmentDaoJdbcImpl(jdbc),
                daoType == SysOrgRoleGrantDao.class ? (SysOrgRoleGrantDao) pausingDao : new SysOrgRoleGrantDaoJdbcImpl(jdbc),
                new InMemoryDao<SysUserPermissionAttr>(List.of()).proxy(SysUserPermissionAttrDao.class),
                new SysOrgGrantScopeDaoJdbcImpl(jdbc), users.proxy(SysUserDao.class), roles.proxy(SysRoleDao.class),
                domainMembership, transactions, jdbc);
    }

    @SuppressWarnings("unchecked")
    static <D> D dao(D real, Class<D> type, Class<?> failingDao, String failingMethod) {
        if (type != failingDao) return real;
        return (D) Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] { type }, (proxy, method, args) -> {
            if (method.getName().equals(failingMethod)) throw new IllegalStateException("injected failure");
            try {
                return method.invoke(real, args);
            } catch (InvocationTargetException error) {
                throw error.getCause();
            }
        });
    }

    int count(String sql) {
        return jdbc.queryForObject(sql, Integer.class);
    }

    @Test
    void graphCountsIncludeScopeOnlyRecipientsAndDeduplicateAcrossGrantRows() {
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id) VALUES ('foreign', 'B')");
        jdbc.update("""
                INSERT INTO sys_org_position (id, domain_id, org_id) VALUES ('lead', 'A', 'sales'), ('other', 'B', 'foreign')
                """);
        jdbc.update("""
                INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id)
                VALUES ('g1', 'A', 'organization', 'sales', 'r1'), ('g2', 'A', 'organization', 'sales', 'r2'),
                       ('g3', 'B', 'position', 'other', 'r3')
                """);
        jdbc.update("""
                INSERT INTO sys_org_grant_scope (id, domain_id, grant_type, source_id, scope_type)
                VALUES ('s1', 'A', 'organization', 'sales', 'self_subtree'),
                       ('s2', 'A', 'subtree', 'sales', 'self_descendants'),
                       ('s3', 'A', 'subtree', 'sales', 'self_subtree'),
                       ('s4', 'B', 'subtree', 'foreign', 'self_subtree')
                """);

        var directory = new MemberOrganizationDirectory(organization(null, null));
        assertEquals(new io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.Counts(3, 1, 2), directory.countInDomain("A"));
        assertEquals(new io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.Counts(1, 1, 2), directory.countInDomain("B"));
    }

    @Test
    void instanceDirectoriesKeepSameDomainNamesAndActualRecipientsOnly() {
        jdbc.update("UPDATE sys_org_unit SET code = 'S' WHERE id = 'sales'");
        jdbc.update("UPDATE sys_org_unit SET name = '' WHERE id = 'west'");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, name) VALUES ('foreign', 'B', 'Foreign')");
        jdbc.update("""
                INSERT INTO sys_org_position (id, domain_id, org_id, name)
                VALUES ('lead', 'A', 'sales', 'Lead'), ('west-post', 'A', 'west', 'West post'),
                       ('dangling', 'A', 'foreign', 'No local parent'), ('no-org', 'A', '', 'No parent'),
                       ('foreign-post', 'B', 'foreign', 'Foreign position')
                """);
        jdbc.update("""
                INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id)
                VALUES ('g1', 'A', 'organization', 'sales', 'r1'), ('g2', 'A', 'organization', 'sales', 'r2'),
                       ('g3', 'A', 'position', 'lead', 'r1'), ('g4', 'B', 'organization', 'foreign', 'r1')
                """);
        jdbc.update("""
                INSERT INTO sys_org_grant_scope (id, domain_id, grant_type, source_id, scope_type)
                VALUES ('s1', 'A', 'organization', 'sales', 'self_subtree'),
                       ('s2', 'A', 'subtree', 'ops', 'self_descendants'),
                       ('s3', 'A', 'organization', 'foreign', 'self_subtree')
                """);

        var directory = new MemberOrganizationDirectory(organization(null, null));
        assertEquals(Set.of(new UnitInstance("sales", "Sales", "S"), new UnitInstance("ops", "Ops", null),
                new UnitInstance("west", "", null)), Set.copyOf(directory.unitInstances("A")));
        assertEquals(Set.of(new PositionInstance("lead", "Lead", "Sales"), new PositionInstance("west-post", "West post", "west"),
                new PositionInstance("dangling", "No local parent", null)), Set.copyOf(directory.positionInstances("A")));
        var grants = directory.grantInstances("A");
        assertEquals(4, grants.size());
        assertEquals(Set.of(new GrantInstance("organization:sales", "organization", "sales", "Sales"),
                new GrantInstance("position:lead", "position", "lead", "Lead"),
                new GrantInstance("subtree:ops", "subtree", "ops", "Ops"),
                new GrantInstance("organization:foreign", "organization", "foreign", null)), Set.copyOf(grants));
    }

    @Test
    void organizationNeighborsScopeActualEndpointsAndKeepTheLegacyChildOrder() {
        jdbc.update("UPDATE sys_org_unit SET code = 'OPS' WHERE id = 'ops'");
        jdbc.update("""
                INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort)
                VALUES ('first', 'A', 'ops', 'First', -1), ('last', 'A', 'ops', 'Last', 2),
                       ('self', 'A', 'self', 'Self', 1), ('0', 'A', '0', 'Root sentinel', 0),
                       ('foreign', 'B', 'ops', 'Foreign', 0), ('dangling', 'A', 'foreign', 'Dangling', 0)
                """);
        jdbc.update("""
                INSERT INTO sys_org_position (id, domain_id, org_id, name)
                VALUES ('lead', 'A', 'ops', 'Lead'), ('dangling-post', 'A', 'foreign', 'No local parent'),
                       ('foreign-post', 'B', 'ops', 'Foreign position'), ('other', 'A', 'sales', 'Other position')
                """);
        var directory = new MemberOrganizationDirectory(organization(null, null));
        assertEquals(List.of(new UnitInstance("ops", "Ops", "OPS")), directory.unitCenter("A", "ops"));
        assertEquals(List.of(new PositionInstance("lead", "Lead", "Ops")), directory.positionCenter("A", "lead"));
        assertTrue(directory.unitCenter("A", "foreign").isEmpty());
        assertTrue(directory.positionCenter("A", "foreign-post").isEmpty());

        var incoming = new Link("sales", "ops");
        var children = List.of(new Link("ops", "first"), new Link("ops", "last"));
        assertEquals(children, directory.unitChildLinks("A", "ops", true, false).links());
        assertEquals(List.of(incoming), directory.unitChildLinks("A", "ops", false, true).links());
        assertEquals(List.of(children.getFirst(), incoming, children.getLast()),
                directory.unitChildLinks("A", "ops", true, true).links());
        for (String id : List.of("self", "dangling", "sales")) {
            assertTrue(directory.unitChildLinks("A", id, false, true).links().isEmpty());
        }

        var reports = directory.unitPositionLinks("A", "ops", true);
        assertEquals(List.of(new Link("ops", "lead")), reports.links());
        assertEquals(List.of(new Name("ops", "Ops", null, "OPS")), reports.fromNames());
        assertEquals(List.of(new Name("lead", "Lead", null, "Ops")), reports.toNames());
        assertEquals(reports, directory.unitPositionLinks("A", "lead", false));
        var dangling = directory.unitPositionLinks("A", "dangling-post", false);
        assertEquals(List.of(new Link("foreign", "dangling-post")), dangling.links());
        assertTrue(dangling.fromNames().isEmpty());
    }

    @Test
    void memberNeighborsUseStoredDomainRelationsWithoutRequiringReadabilityOfTheirReferences() {
        jdbc.update("""
                INSERT INTO sys_org_membership (id, domain_id, user_id, org_id)
                VALUES ('m1', 'A', 'u1', 'ops'), ('m2', 'A', 'orphan', 'ops'),
                       ('m3', 'A', 'u1', 'missing-unit'), ('m4', 'B', 'foreign', 'ops'),
                       ('m5', 'A', 'u2', 'sales')
                """);
        jdbc.update("""
                INSERT INTO sys_org_position (id, domain_id, org_id, name)
                VALUES ('lead', 'A', 'ops', 'Lead'), ('foreign-post', 'B', 'ops', 'Hidden')
                """);
        jdbc.update("""
                INSERT INTO sys_org_position_assignment (id, domain_id, user_id, position_id)
                VALUES ('a1', 'A', 'u1', 'lead'), ('a2', 'A', 'orphan', 'lead'),
                       ('a3', 'A', 'u1', 'foreign-post'), ('a4', 'B', 'foreign', 'lead')
                """);
        var directory = new MemberOrganizationDirectory(organization(null, null));
        var membership = MemberRelation.UNIT_MEMBERSHIP;
        var assignment = MemberRelation.POSITION_ASSIGNMENT;
        var units = directory.memberLinks("A", membership, "u1", true);
        assertEquals(Set.of(new Link("u1", "ops"), new Link("u1", "missing-unit")), Set.copyOf(units.links()));
        assertEquals(List.of(new Name("ops", "Ops", null)), units.toNames());
        var positions = directory.memberLinks("A", assignment, "u1", true);
        assertEquals(Set.of(new Link("u1", "lead"), new Link("u1", "foreign-post")), Set.copyOf(positions.links()));
        assertEquals(List.of(new Name("lead", "Lead", null, "Ops")), positions.toNames());
        assertTrue(positions.fromNames().isEmpty());
        assertEquals(Set.of(new Link("u1", "ops"), new Link("orphan", "ops")),
                Set.copyOf(directory.memberLinks("A", membership, "ops", false).links()));
        assertEquals(Set.of(new Link("u1", "lead"), new Link("orphan", "lead")),
                Set.copyOf(directory.memberLinks("A", assignment, "lead", false).links()));
        assertEquals(Set.of("u1", "orphan"), directory.linkedMemberIds("A", membership, "ops"));
        assertEquals(Set.of("u1", "orphan"), directory.linkedMemberIds("A", assignment, "lead"));
    }

    @Test
    void grantNeighborsUseOnlyActualRecipientsAndRoleGrantRowsInTheDomain() {
        jdbc.update("""
                INSERT INTO sys_org_position (id, domain_id, org_id, name)
                VALUES ('lead', 'A', 'ops', 'Lead'), ('foreign-post', 'B', 'other', 'Hidden')
                """);
        jdbc.update("""
                INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id)
                VALUES ('g1', 'A', 'organization', 'ops', 'r'), ('g2', 'A', 'organization', 'ops', 'other-role'),
                       ('g3', 'A', 'position', 'foreign-post', 'r'), ('g4', 'B', 'position', 'lead', 'r')
                """);
        jdbc.update("""
                INSERT INTO sys_org_grant_scope (id, domain_id, grant_type, source_id, scope_type)
                VALUES ('s1', 'A', 'organization', 'ops', 'self_subtree'),
                       ('s2', 'A', 'subtree', 'ops', 'self_descendants'),
                       ('s3', 'A', 'position', 'lead', 'self_organization')
                """);
        var directory = new MemberOrganizationDirectory(organization(null, null));
        assertEquals(List.of(new GrantInstance("position:lead", "position", "lead", "Lead")),
                directory.grantCenter("A", "position:lead"));
        assertTrue(directory.grantCenter("A", "organization:sales").isEmpty());
        assertTrue(directory.grantCenter("A", "invalid-key").isEmpty());
        var units = directory.grantRecipientLinks("A", "ops", false, false);
        assertEquals(Set.of(new Link("organization:ops", "ops"), new Link("subtree:ops", "ops")), Set.copyOf(units.links()));
        assertEquals(2, units.links().size());
        var position = directory.grantRecipientLinks("A", "position:lead", true, true);
        assertEquals(List.of(new Link("position:lead", "lead")), position.links());
        assertEquals(List.of(new Name("lead", "Lead", null, "Ops")), position.toNames());
        assertEquals(List.of(new Link("position:lead", "lead")), directory.grantRecipientLinks("A", "lead", false, true).links());
        assertTrue(directory.grantRecipientLinks("A", "position:lead", true, false).links().isEmpty());
        assertTrue(directory.grantRecipientLinks("A", "position:foreign-post", true, true).toNames().isEmpty());
        assertTrue(directory.grantRoleLinks("A", "position:lead", true).links().isEmpty());
        assertEquals(Set.of("r", "other-role"), directory.linkedGrantRoleIds("A", "organization:ops"));
        var role = directory.grantRoleLinks("A", "r", false);
        assertEquals(Set.of(new Link("organization:ops", "r"), new Link("position:foreign-post", "r")), Set.copyOf(role.links()));
        assertEquals(Set.of(new GrantInstance("organization:ops", "organization", "ops", "Ops"),
                new GrantInstance("position:foreign-post", "position", "foreign-post", null)), Set.copyOf(role.grants()));
    }

    @Test
    void removingAMembershipIsRolledBackAsAWholeWhenALaterStepFails() {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        working.saveMembership("u1", "ops", "A");
        working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of("u1")), "A");

        // The membership row is deleted first; the assignment cleanup then fails.
        OrganizationSvcImpl failing = organization(SysOrgPositionAssignmentDao.class, "deleteByCdt");
        assertThrows(IllegalStateException.class, () -> failing.removeMembership("u1", "sales", "A"));
        assertEquals(2, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u1'"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position_assignment"));

        working.removeMembership("u1", "sales", "A");
        assertEquals(List.of("ops"), jdbc.queryForList("SELECT org_id FROM sys_org_membership", String.class));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position_assignment"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position"));
    }

    @Test
    void creatingAPositionIsAllOrNothingSoARetryCreatesItOnce() {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        PositionDraft head = new PositionDraft(null, "sales", "Head", "", Set.of("u1"));

        // The assignees are written last; their failure must also undo the position.
        OrganizationSvcImpl failing = organization(SysOrgPositionAssignmentDao.class, "insertBatch");
        assertThrows(IllegalStateException.class, () -> failing.savePosition(head, "A"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position_assignment"));

        String id = working.savePosition(head, "A");
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position_assignment WHERE position_id = '" + id + "'"));
    }

    @Test
    void movingAGrantToAnotherRecipientLeavesNoHalfWhenAStepFails() {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        String head = working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of("u1")), "A");
        GrantRecipient members = new GrantRecipient("organization", "sales");
        GrantScope subtree = new GrantScope("subtree", "sales", null);
        working.saveGrant(new GrantDraft(null, members, Set.of("r1"), Set.of(subtree)), "A");

        // The wide common grant is removed first and the shared scopes are written last.
        GrantDraft toHead = new GrantDraft(members, new GrantRecipient("position", head), Set.of("r1"), Set.of(subtree));
        OrganizationSvcImpl failing = organization(SysOrgGrantScopeDao.class, "insertBatch");
        assertThrows(IllegalStateException.class, () -> failing.saveGrant(toHead, "A"));
        assertEquals(List.of(Map.of("grant_type", "organization", "source_id", "sales")),
                jdbc.queryForList("SELECT grant_type, source_id FROM sys_org_role_grant"));
        assertEquals(List.of(Map.of("grant_type", "organization", "source_id", "sales")),
                jdbc.queryForList("SELECT grant_type, source_id FROM sys_org_grant_scope"));

        working.saveGrant(toHead, "A");
        assertEquals(List.of(Map.of("grant_type", "position", "source_id", head)),
                jdbc.queryForList("SELECT grant_type, source_id FROM sys_org_role_grant"));
        assertEquals(List.of(Map.of("grant_type", "position", "source_id", head)),
                jdbc.queryForList("SELECT grant_type, source_id FROM sys_org_grant_scope"));
    }

    @Test
    void reviewMalformedOriginalCannotEraseUnrelatedGrants() {
        OrganizationSvcImpl working = organization(null, null);
        working.saveGrant(new GrantDraft(null, new GrantRecipient("organization", "sales"),
                Set.of("r1"), Set.of()), "A");
        working.saveGrant(new GrantDraft(null, new GrantRecipient("organization", "ops"),
                Set.of("r1"), Set.of()), "A");

        GrantDraft malformed = new GrantDraft(new GrantRecipient(null, null),
                new GrantRecipient("organization", "west"), Set.of("r1"), Set.of());
        List<Map<String, Object>> before = jdbc.queryForList(
                "SELECT grant_type, source_id, role_id FROM sys_org_role_grant ORDER BY source_id");
        assertThrows(ServiceException.class, () -> working.saveGrant(malformed, "A"),
                () -> "Remaining grants: " + jdbc.queryForList("SELECT source_id FROM sys_org_role_grant ORDER BY source_id"));
        assertEquals(before, jdbc.queryForList(
                "SELECT grant_type, source_id, role_id FROM sys_org_role_grant ORDER BY source_id"));
    }

    @Test
    void reviewEditingOtherFieldsCanKeepAnExistingInactiveMemberScope() {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "ops", "A");
        working.saveMembership("u2", "sales", "A");
        GrantRecipient recipient = new GrantRecipient("organization", "sales");
        GrantScope member = new GrantScope("member", "ops", "u1");
        working.saveGrant(new GrantDraft(null, recipient, Set.of(), Set.of(member)), "A");
        working.removeMembership("u1", "ops", "A");
        assertTrue(working.getUserAuthorization("u2", "A").shares().isEmpty());

        assertDoesNotThrow(() -> working.saveGrant(new GrantDraft(recipient, recipient,
                Set.of("r1"), Set.of(member)), "A"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE user_id = 'u1'"));
        assertTrue(working.getUserAuthorization("u2", "A").shares().isEmpty());
    }

    @Test
    void reviewConcurrentMovesOfOneGrantCannotCreateTwoSuccessors() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        GrantRecipient original = new GrantRecipient("organization", "sales");
        working.saveGrant(new GrantDraft(null, original, Set.of("r1"), Set.of()), "A");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        OrganizationSvcImpl first = pausing(SysOrgRoleGrantDao.class, "deleteByCdt", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> a = threads.submit(() -> first.saveGrant(new GrantDraft(original,
                    new GrantRecipient("organization", "ops"), Set.of("r1"), Set.of()), "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> b = threads.submit(() -> working.saveGrant(new GrantDraft(original,
                    new GrantRecipient("organization", "west"), Set.of("r1"), Set.of()), "A"));
            boolean secondFinished;
            try {
                b.get(500, TimeUnit.MILLISECONDS);
                secondFinished = true;
            } catch (TimeoutException waitingForTheOriginalRecipient) {
                secondFinished = false;
            }
            resume.countDown();
            a.get(10, TimeUnit.SECONDS);
            if (!secondFinished) {
                ExecutionException error = assertThrows(ExecutionException.class,
                        () -> b.get(10, TimeUnit.SECONDS));
                assertInstanceOf(OwnerRefusal.class, error.getCause());
            }
            assertEquals(List.of("ops"), jdbc.queryForList(
                    "SELECT source_id FROM sys_org_role_grant ORDER BY source_id", String.class));
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
    }

    @Test
    void reviewOrganizationDeletionCannotRaceWithJoiningIt() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        OrganizationSvcImpl joining = pausing(SysOrgMembershipDao.class, "insert", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> join = threads.submit(() -> joining.saveMembership("u1", "west", "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> delete = threads.submit(() -> working.deleteOrgUnit("west", "A"));
            assertThrows(TimeoutException.class, () -> delete.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            join.get(10, TimeUnit.SECONDS);
            delete.get(10, TimeUnit.SECONDS);
            // The deletion waited for the join and ended the new membership with the organization.
            assertEquals(0, count("SELECT COUNT(*) FROM sys_org_unit WHERE id = 'west'"));
            assertEquals(0, count("SELECT COUNT(*) FROM sys_org_membership WHERE org_id = 'west'"));
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
    }

    @Test
    void aMoveWaitingOnTheDeletionOfItsOriginalGrantFailsAndLeavesNoGrant() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        GrantRecipient original = new GrantRecipient("organization", "sales");
        working.saveGrant(new GrantDraft(null, original, Set.of("r1"), Set.of(new GrantScope("subtree", "sales", null))), "A");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // The deletion holds the original recipient and stops right before removing its rows.
        OrganizationSvcImpl deleting = pausing(SysOrgRoleGrantDao.class, "deleteByCdt", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> deletion = threads.submit(() -> deleting.deleteGrant(original, "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> move = threads.submit(() -> working.saveGrant(new GrantDraft(original,
                    new GrantRecipient("organization", "ops"), Set.of("r1"), Set.of()), "A"));
            assertThrows(TimeoutException.class, () -> move.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            deletion.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> move.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_role_grant"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope"));
    }

    @Test
    void concurrentJoinsOfTheSameOrganizationKeepOneMembership() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // A has checked that u1 is not yet a member and stops before inserting; B then joins the same organization
        // and waits until A commits.
        OrganizationSvcImpl first = pausing(SysOrgMembershipDao.class, "insert", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> a = threads.submit(() -> first.saveMembership("u1", "sales", "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> b = threads.submit(() -> working.saveMembership("u1", "sales", "A"));
            assertThrows(TimeoutException.class, () -> b.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            a.get(10, TimeUnit.SECONDS);
            // Joining again is a successful no-op.
            b.get(10, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u1'"));
    }

    @Test
    void aRemovalWaitsForAPositionEditThatAlreadyCheckedTheMembership() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        working.saveMembership("u2", "sales", "A");
        String head = working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of("u1")), "A");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // The editor has checked that u1 and u2 belong to Sales and stops right before writing the holders.
        OrganizationSvcImpl editor = pausing(SysOrgPositionAssignmentDao.class, "deleteByCdt", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<String> edit = threads.submit(() -> editor.savePosition(
                    new PositionDraft(head, "sales", "Head", "", Set.of("u1", "u2")), "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> removal = threads.submit(() -> working.removeMembership("u1", "sales", "A"));
            assertThrows(TimeoutException.class, () -> removal.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            edit.get(10, TimeUnit.SECONDS);
            removal.get(10, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        // The removal ran after the edit and took u1's assignment with it; u2 keeps the position.
        assertEquals(List.of("u2"), jdbc.queryForList(
                "SELECT user_id FROM sys_org_position_assignment WHERE position_id = ?", String.class, head));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u1'"));
    }

    /** The user's memberships as "org:locked", sorted. */
    List<String> memberships(String userId) {
        return jdbc.queryForList("SELECT org_id || ':' || locked FROM sys_org_membership "
                + "WHERE user_id = ? ORDER BY 1", String.class, userId);
    }

    @Test
    void aReplacementIsAllOrNothing() {
        OrganizationSvcImpl working = organization(null, null);
        working.replaceMemberships(List.of(new UserMemberships("u1", List.of("west"))), "A");
        List<UserMemberships> batch = List.of(new UserMemberships("u1", List.of("sales")),
                new UserMemberships("u2", List.of("ops")));

        // u1's West membership ends before the new memberships are inserted, which then fails.
        OrganizationSvcImpl failing = organization(SysOrgMembershipDao.class, "insertBatch");
        assertThrows(IllegalStateException.class, () -> failing.replaceMemberships(batch, "A"));
        assertEquals(List.of("west:0"), memberships("u1"));
        assertEquals(List.of(), memberships("u2"));

        assertEquals(2, working.replaceMemberships(batch, "A"));
        assertEquals(List.of("sales:0"), memberships("u1"));
        assertEquals(List.of("ops:0"), memberships("u2"));
    }

    @Test
    void aJoinWaitingOnAReplacementKeepsOneMembership() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // The replacement has found no membership and stops right before inserting it.
        OrganizationSvcImpl replacing = pausing(SysOrgMembershipDao.class, "insertBatch", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> replace = threads.submit(() -> replacing.replaceMemberships(
                    List.of(new UserMemberships("u1", List.of("sales"))), "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> join = threads.submit(() -> working.saveMembership("u1", "sales", "A"));
            assertThrows(TimeoutException.class, () -> join.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            replace.get(10, TimeUnit.SECONDS);
            join.get(10, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        assertEquals(List.of("sales:0"), memberships("u1"));
    }

    @Test
    void aReplacementWaitingOnALockCannotLeaveTheLockedMembershipOut() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // The lock has read the membership and stops right before writing the lock.
        OrganizationSvcImpl locking = pausing(SysOrgMembershipDao.class, "updateSelective", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> lock = threads.submit(() -> locking.setMembershipLocked("u1", "sales", true, "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> replace = threads.submit(() -> working.replaceMemberships(
                    List.of(new UserMemberships("u1", List.of("ops"))), "A"));
            assertThrows(TimeoutException.class, () -> replace.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            lock.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> replace.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        assertEquals(List.of("sales:1"), memberships("u1"));
    }

    @Test
    void aReplacementEndingAMembershipAfterAPositionEditTakesTheNewAssignmentWithIt() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        working.replaceMemberships(List.of(new UserMemberships("u1", List.of("sales"))), "A");
        String head = working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of()), "A");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        // The editor has checked that u1 belongs to Sales and stops right before writing the holders.
        OrganizationSvcImpl editor = pausing(SysOrgPositionAssignmentDao.class, "insertBatch", paused, resume);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<String> edit = threads.submit(() -> editor.savePosition(
                    new PositionDraft(head, "sales", "Head", "", Set.of("u1")), "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> replace = threads.submit(() -> working.replaceMemberships(
                    List.of(new UserMemberships("u1", List.of())), "A"));
            assertThrows(TimeoutException.class, () -> replace.get(500, TimeUnit.MILLISECONDS));
            resume.countDown();
            edit.get(10, TimeUnit.SECONDS);
            replace.get(10, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
        // Nobody holds a position in an organization they no longer belong to.
        assertEquals(List.of(), memberships("u1"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position_assignment"));
    }

    /** Runs one delete in its own transaction on another thread and keeps it open until commit is released. */
    Future<?> pendingDeletion(ExecutorService threads, String sql, String id, CountDownLatch deleted, CountDownLatch commit) {
        return threads.submit(() -> transactions.execute(status -> {
            jdbc.update(sql, id);
            deleted.countDown();
            try {
                assertTrue(commit.await(10, TimeUnit.SECONDS));
            } catch (InterruptedException error) {
                throw new IllegalStateException(error);
            }
            return null;
        }));
    }

    @Test
    void aPositionSaveWaitingOnItsDeletionFailsWithoutLeavingRelations() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "sales", "A");
        String head = working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of()), "A");
        CountDownLatch deleted = new CountDownLatch(1);
        CountDownLatch commit = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> deletion = pendingDeletion(threads, "DELETE FROM sys_org_position WHERE id = ?", head, deleted, commit);
            assertTrue(deleted.await(10, TimeUnit.SECONDS));
            Future<String> save = threads.submit(() -> working.savePosition(
                    new PositionDraft(head, "sales", "Head", "", Set.of("u1")), "A"));
            assertThrows(TimeoutException.class, () -> save.get(500, TimeUnit.MILLISECONDS));
            commit.countDown();
            deletion.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> save.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            commit.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position_assignment"));
    }

    @Test
    void aGrantWaitingOnTheDeletionOfAPositionItSharesFailsWithoutAScope() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        String clerk = working.savePosition(new PositionDraft(null, "sales", "Clerk", "", Set.of()), "A");
        CountDownLatch deleted = new CountDownLatch(1);
        CountDownLatch commit = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> deletion = pendingDeletion(threads, "DELETE FROM sys_org_position WHERE id = ?", clerk, deleted, commit);
            assertTrue(deleted.await(10, TimeUnit.SECONDS));
            Future<?> save = threads.submit(() -> working.saveGrant(new GrantDraft(null,
                    new GrantRecipient("subtree", "sales"), Set.of(), Set.of(new GrantScope("position", clerk, null))), "A"));
            assertThrows(TimeoutException.class, () -> save.get(500, TimeUnit.MILLISECONDS));
            commit.countDown();
            deletion.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> save.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            commit.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope"));
    }

    @Test
    void creatingAPositionWaitingOnTheOrganizationsDeletionFailsWithoutAReference() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch deleted = new CountDownLatch(1);
        CountDownLatch commit = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> deletion = pendingDeletion(threads, "DELETE FROM sys_org_unit WHERE id = ?", "west", deleted, commit);
            assertTrue(deleted.await(10, TimeUnit.SECONDS));
            Future<?> created = threads.submit(() ->
                    working.savePosition(new PositionDraft(null, "west", "Clerk", "", Set.of()), "A"));
            assertThrows(TimeoutException.class, () -> created.get(500, TimeUnit.MILLISECONDS));
            commit.countDown();
            deletion.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> created.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            commit.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position"));
    }

    @Test
    void creatingAChildWaitingOnTheParentsDeletionFailsWithoutAChild() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        OrganizationSvcImpl deleting = pausing(SysOrgUnitDao.class, "deleteById", paused, resume);
        List<Throwable> secondError = new java.util.ArrayList<>();
        boolean overlapped = overlap(() -> {
                    deleting.deleteOrgUnit("west", "A");
                    return null;
                },
                () -> working.saveOrgUnit(SysOrgUnit.builder().parentId("west").name("West child").build(), "A"),
                paused, resume, secondError);
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_unit WHERE id = 'west' OR parent_id = 'west'"));
        assertEquals(1, secondError.size());
        assertInstanceOf(OwnerRefusal.class, secondError.getFirst());
        assertFalse(overlapped, "the child must wait for the deletion");
    }

    /**
     * Runs first (paused right before its unit write) and then second; returns whether second finished while
     * first was still paused, after letting first finish.
     */
    boolean overlap(java.util.concurrent.Callable<?> first, java.util.concurrent.Callable<?> second,
            CountDownLatch paused, CountDownLatch resume, List<Throwable> secondError) throws Exception {
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> a = threads.submit(first);
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<?> b = threads.submit(second);
            boolean secondFinished;
            try {
                b.get(500, TimeUnit.MILLISECONDS);
                secondFinished = true;
            } catch (TimeoutException waiting) {
                secondFinished = false;
            }
            resume.countDown();
            a.get(10, TimeUnit.SECONDS);
            try {
                b.get(10, TimeUnit.SECONDS);
            } catch (ExecutionException error) {
                secondError.add(error.getCause());
            }
            return secondFinished;
        } finally {
            resume.countDown();
            threads.shutdownNow();
        }
    }

    @Test
    void concurrentMovesOfDisjointOrganizationsCannotCloseACycle() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        // sales > ops, west (setup); a and b under sales, c under a, d under b.
        String[][] tree = { { "a", "sales" }, { "b", "sales" }, { "c", "a" }, { "d", "b" } };
        for (String[] unit : tree) {
            jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES (?, 'A', ?, ?, 0)",
                    unit[0], unit[1], unit[0]);
        }
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        OrganizationSvcImpl moving = pausing(SysOrgUnitDao.class, "saveOrUpdate", paused, resume);
        List<Throwable> secondError = new java.util.ArrayList<>();
        boolean overlapped = overlap(
                () -> moving.saveOrgUnit(SysOrgUnit.builder().id("a").parentId("d").name("a").build(), "A"),
                () -> working.saveOrgUnit(SysOrgUnit.builder().id("b").parentId("c").name("b").build(), "A"),
                paused, resume, secondError);
        // Every unit still reaches the root.
        Map<String, String> parents = new java.util.HashMap<>();
        jdbc.queryForList("SELECT id, parent_id FROM sys_org_unit").forEach(row ->
                parents.put((String) row.get("id"), (String) row.get("parent_id")));
        for (String id : parents.keySet()) {
            java.util.Set<String> seen = new java.util.HashSet<>();
            for (String current = id; !"0".equals(current); current = parents.get(current)) {
                assertTrue(seen.add(current), "cycle through " + current + ": " + parents);
            }
        }
        assertEquals(1, secondError.size());
        assertInstanceOf(OwnerRefusal.class, secondError.getFirst());
        assertFalse(overlapped, "the second structural write must wait for the first");
    }

    @Test
    void deletingAPositionDeletesItsOwnGrantInTheSameTransaction() {
        OrganizationSvcImpl working = organization(null, null);
        String head = working.savePosition(new PositionDraft(null, "sales", "Head", "", Set.of()), "A");
        GrantRecipient holders = new GrantRecipient("position", head);
        working.saveGrant(new GrantDraft(null, holders, Set.of("r1"),
                Set.of(new GrantScope("subtree", "sales", null), new GrantScope("position", head, null))), "A");

        // The grant is removed first and the position last; a failing last step leaves both.
        OrganizationSvcImpl failing = organization(SysOrgPositionDao.class, "deleteById");
        assertThrows(IllegalStateException.class, () -> failing.deletePosition(head, "A"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_role_grant WHERE source_id = '" + head + "'"));
        assertEquals(2, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE source_id = '" + head + "'"));

        working.deletePosition(head, "A");
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_role_grant"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope"));
    }

    @Test
    void aNewRootAndItsPresetGrantAreCreatedTogetherAndOnlyForANewRoot() {
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('E', 'E')");
        OrganizationSvcImpl failing = organization(SysOrgGrantScopeDao.class, "insert");
        assertThrows(IllegalStateException.class,
                () -> failing.saveOrgUnit(SysOrgUnit.builder().parentId("0").name("Root").build(), "E"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_unit WHERE domain_id = 'E'"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE domain_id = 'E'"));

        OrganizationSvcImpl working = organization(null, null);
        String root = working.saveOrgUnit(SysOrgUnit.builder().parentId("0").name("Root").build(), "E");
        assertEquals(List.of(Map.of("grant_type", "subtree", "source_id", root, "scope_type", "self_descendants")),
                jdbc.queryForList("SELECT grant_type, source_id, scope_type FROM sys_org_grant_scope "
                        + "WHERE domain_id = 'E' AND target_id IS NULL AND user_id IS NULL"));
        // Renaming the root, adding a child and saving again after the preset was deleted add nothing.
        working.saveOrgUnit(SysOrgUnit.builder().id(root).parentId("0").name("Renamed").build(), "E");
        working.saveOrgUnit(SysOrgUnit.builder().parentId(root).name("Child").build(), "E");
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE domain_id = 'E'"));
        working.deleteGrant(new GrantRecipient("subtree", root), "E");
        working.saveOrgUnit(SysOrgUnit.builder().id(root).parentId("0").name("Root").build(), "E");
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE domain_id = 'E'"));
        // Deleting the root removes its preset grant together in one transaction.
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('F', 'F')");
        String other = working.saveOrgUnit(SysOrgUnit.builder().parentId("0").name("Other").build(), "F");
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE domain_id = 'F'"));
        working.deleteOrgUnit(other, "F");
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_unit WHERE domain_id = 'F'"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE domain_id = 'F'"));
    }

    @Test
    void cascadeOrganizationDeletionIsAtomicAndBottomUp() {
        OrganizationSvcImpl working = organization(null, null);
        String child = working.saveOrgUnit(SysOrgUnit.builder().parentId("west").name("West Child").build(), "A");
        working.saveMembership("u1", "west", "A");
        working.saveMembership("u1", child, "A");
        working.setMembershipLocked("u1", child, true, "A");
        String pos = working.savePosition(new PositionDraft(null, child, "Child Lead", "", Set.of("u1")), "A");
        working.saveGrant(new GrantDraft(null, new GrantRecipient("organization", child), Set.of("r1"), Set.of()), "A");
        working.saveGrant(new GrantDraft(null, new GrantRecipient("organization", "ops"), Set.of("r1"),
                Set.of(new GrantScope("organization", child, null), new GrantScope("position", pos, null))), "A");

        // Failing at the final unit delete rolls back all dependent deletions in the transaction.
        OrganizationSvcImpl failing = organization(SysOrgUnitDao.class, "deleteById");
        assertThrows(IllegalStateException.class, () -> failing.deleteOrgUnit("west", "A"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_unit WHERE id = 'west'"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_unit WHERE id = '" + child + "'"));
        assertEquals(2, count("SELECT COUNT(*) FROM sys_org_membership WHERE org_id IN ('west', '" + child + "')"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position WHERE id = '" + pos + "'"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_position_assignment WHERE position_id = '" + pos + "'"));
        assertEquals(2, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE source_id = 'ops'"));

        // Succeeding deletes child before parent and leaves zero dangling references while keeping ops's own role grant.
        working.deleteOrgUnit("west", "A");
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_unit WHERE id IN ('west', '" + child + "')"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_membership WHERE org_id IN ('west', '" + child + "')"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position WHERE id = '" + pos + "'"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_position_assignment WHERE position_id = '" + pos + "'"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_role_grant WHERE source_id = '" + child + "'"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE target_id IN ('west', '" + child + "', '" + pos + "')"));
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_role_grant WHERE source_id = 'ops'"));
    }

    @Test
    void concurrentRootsOfAnEmptyDomainLeaveOneTree() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('E', 'E')");
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        OrganizationSvcImpl creating = pausing(SysOrgUnitDao.class, "saveOrUpdate", paused, resume);
        List<Throwable> secondError = new java.util.ArrayList<>();
        boolean overlapped = overlap(
                () -> creating.saveOrgUnit(SysOrgUnit.builder().parentId("0").name("One").build(), "E"),
                () -> working.saveOrgUnit(SysOrgUnit.builder().parentId("0").name("Two").build(), "E"),
                paused, resume, secondError);
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_unit WHERE domain_id = 'E' AND parent_id = '0'"));
        assertEquals(1, secondError.size());
        assertInstanceOf(OwnerRefusal.class, secondError.getFirst());
        assertFalse(overlapped, "the second root must wait for the first");
    }

    @Test
    void joiningAnOrganizationWaitingOnTheDomainRemovalFailsWithoutAMembership() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        CountDownLatch deleted = new CountDownLatch(1);
        CountDownLatch commit = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(2);
        try {
            Future<?> removal = pendingDeletion(threads,
                    "DELETE FROM sys_domain_membership WHERE domain_id = 'A' AND user_id = ?", "u2", deleted, commit);
            assertTrue(deleted.await(10, TimeUnit.SECONDS));
            Future<?> join = threads.submit(() -> working.saveMembership("u2", "sales", "A"));
            assertThrows(TimeoutException.class, () -> join.get(500, TimeUnit.MILLISECONDS));
            commit.countDown();
            removal.get(10, TimeUnit.SECONDS);
            ExecutionException error = assertThrows(ExecutionException.class, () -> join.get(10, TimeUnit.SECONDS));
            assertInstanceOf(OwnerRefusal.class, error.getCause());
        } finally {
            commit.countDown();
            threads.shutdownNow();
        }
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u2'"));
    }

    @Test
    void directorySyncLockSerializesConcurrentMembershipLockAndRemoval() throws Exception {
        OrganizationSvcImpl working = organization(null, null);
        working.saveMembership("u1", "ops", "A");
        working.saveMembership("u2", "west", "A");
        CountDownLatch syncLocked = new CountDownLatch(1);
        CountDownLatch releaseSync = new CountDownLatch(1);
        ExecutorService threads = Executors.newFixedThreadPool(3);
        try {
            Future<?> syncTx = threads.submit(() -> transactions.executeWithoutResult(status -> {
                working.lockDomainForDirectorySync("A");
                syncLocked.countDown();
                try {
                    assertTrue(releaseSync.await(10, TimeUnit.SECONDS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new AssertionError(e);
                }
            }));
            assertTrue(syncLocked.await(10, TimeUnit.SECONDS));

            Future<?> lockAttempt = threads.submit(() -> working.setMembershipLocked("u1", "ops", true, "A"));
            Future<?> removeAttempt = threads.submit(() -> working.removeMembership("u2", "west", "A"));
            assertThrows(TimeoutException.class, () -> lockAttempt.get(300, TimeUnit.MILLISECONDS));
            assertThrows(TimeoutException.class, () -> removeAttempt.get(300, TimeUnit.MILLISECONDS));

            releaseSync.countDown();
            syncTx.get(10, TimeUnit.SECONDS);
            lockAttempt.get(10, TimeUnit.SECONDS);
            removeAttempt.get(10, TimeUnit.SECONDS);
        } finally {
            releaseSync.countDown();
            threads.shutdownNow();
        }
        assertEquals(1, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u1' AND org_id = 'ops' AND locked = 1"));
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_membership WHERE user_id = 'u2' AND org_id = 'west'"));
    }

    @Test
    void codesAreBackfilledOnceAndSurviveRenamesMovesAndSyncStyleUpdates() {
        jdbc.execute("ALTER TABLE sys_org_unit DROP COLUMN code");
        var upgrade = new io.ontomato.dataengine.upgrade.OrgUnitCodeUpgrade(jdbc);
        upgrade.run();
        var legacy = jdbc.queryForList("SELECT code FROM sys_org_unit ORDER BY id", String.class);
        assertEquals(3, Set.copyOf(legacy).size());
        upgrade.run();
        assertEquals(legacy, jdbc.queryForList("SELECT code FROM sys_org_unit ORDER BY id", String.class));
        assertThrows(org.springframework.dao.DataIntegrityViolationException.class,
                () -> jdbc.update("UPDATE sys_org_unit SET code=NULL WHERE id='west'"));

        var service = organization(null, null);
        String id = service.saveOrgUnit(SysOrgUnit.builder().parentId("sales").name("New").build(), "A");
        String generated = jdbc.queryForObject("SELECT code FROM sys_org_unit WHERE id=?", String.class, id);
        assertFalse(generated.isBlank());
        assertNotEquals(id, generated);
        service.saveOrgUnit(SysOrgUnit.builder().id(id).parentId("west").name("Moved").build(), "A");
        assertEquals(generated, jdbc.queryForObject("SELECT code FROM sys_org_unit WHERE id=?", String.class, id));
        var unit = SysOrgUnit.builder().id(id).parentId("west").name("Moved").code(" 001 ").build();
        service.saveOrgUnit(unit, "A");
        assertEquals("001", jdbc.queryForObject("SELECT code FROM sys_org_unit WHERE id=?", String.class, id));
        String customId = service.saveOrgUnit(
                SysOrgUnit.builder().parentId("sales").name("Custom").code(" 002 ").build(), "A");
        assertEquals("002", jdbc.queryForObject("SELECT code FROM sys_org_unit WHERE id=?", String.class, customId));
        var duplicate = assertThrows(OwnerRefusal.class, () -> service.saveOrgUnit(
                SysOrgUnit.builder().parentId("sales").name("Duplicate").code("002").build(), "A"));
        assertEquals("ORG_UNIT_CODE_EXISTS", duplicate.code());
        String blankCodeId = service.saveOrgUnit(
                SysOrgUnit.builder().parentId("sales").name("Generated").code("   ").build(), "A");
        String generatedFromBlank = jdbc.queryForObject(
                "SELECT code FROM sys_org_unit WHERE id=?", String.class, blankCodeId);
        assertTrue(generatedFromBlank.startsWith("org-"));
        assertNotEquals(blankCodeId, generatedFromBlank);
        assertThrows(org.springframework.dao.DuplicateKeyException.class,
                () -> jdbc.update("UPDATE sys_org_unit SET code='001' WHERE id='west'"));
        jdbc.update("INSERT INTO sys_org_unit (id,domain_id,parent_id,name,code) VALUES ('other','B','0','Other','001')");
        unit.setCode(" ");
        assertThrows(RuntimeException.class, () -> service.saveOrgUnit(unit, "A"));
        assertEquals("001", jdbc.queryForObject("SELECT code FROM sys_org_unit WHERE id=?", String.class, id));
    }
}
