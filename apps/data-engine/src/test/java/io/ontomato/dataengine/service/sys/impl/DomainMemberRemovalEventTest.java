package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysApiKey;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.PlatformEvents.MembershipInstance;
import io.ontomato.dataengine.test.EmptyLockTables;
import io.ontomato.dataengine.test.NoDerivedAttributes;
import io.ontomato.dataengine.upgrade.MembershipSeqColumnUpgrade;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class DomainMemberRemovalEventTest {
    @Test
    void memberRemovalPublishesExactlyTheDomainMembersAndRollsBackOnFailure() {
        var source = new JdbcDataSource();
        source.setURL("jdbc:h2:mem:" + UUID.randomUUID() + ";DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        var jdbc = spy(new JdbcTemplate(source));
        doNothing().when(jdbc).execute(startsWith("SELECT pg_advisory_xact_lock("));
        jdbc.execute("CREATE DOMAIN jsonb AS text");
        jdbc.execute("CREATE DOMAIN timestamptz AS timestamp with time zone");
        jdbc.execute(AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysApiKey.class).ddl());
        EmptyLockTables.createPersonalTables(jdbc);
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(source));
        var events = spy(new PlatformEvents(jdbc));
        events.initialize();
        var memberDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        var domainDao = mock(SysDomainDao.class);
        when(domainDao.getById("A")).thenReturn(new SysDomain("A", "Domain A", ""));
        var userDao = mock(SysUserDao.class);
        var memberships = new DomainMembershipSvc(memberDao, domainDao, userDao);
        var tables = List.of("governed_product_object", "metric_view", "function");
        var members = new LinkedHashMap<String, MembershipInstance>();
        for (String id : List.of("alice", "zoe")) {
            var account = new SysUser();
            account.setId(id);
            account.setActive(1);
            account.setEnable(1);
            when(userDao.getById(id)).thenReturn(account);
            var member = memberships.add(id, "A", false);
            assertFalse(member.getId().isBlank());
            assertTrue(member.getMembershipSeq() > 0);
            members.put(id, new MembershipInstance(member.getId(), member.getMembershipSeq()));
            for (String table : tables) jdbc.update("INSERT INTO " + table + " VALUES ('A', ?, 'personal')", id);
        }
        for (String table : tables) jdbc.update("INSERT INTO " + table + " VALUES ('B', 'alice', 'personal')");
        var users = new UserSvcImpl(null, mock(RoleSvcImpl.class), null, mock(OrganizationSvcImpl.class),
                memberships, memberDao, new SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc, events,
                GovernanceProviders.noop(), null, NoDerivedAttributes.sources());

        var userIds = Set.of("zoe", "alice");
        doAnswer(call -> {
            call.callRealMethod();
            throw new IllegalStateException("Injected failure after writing events");
        }).doCallRealMethod().when(events).appendMemberRemoved("A", members);
        assertThrows(IllegalStateException.class, () -> users.deleteByIds(userIds, "A"));
        assertTrue(events.read(0, 10).events().isEmpty());
        assertEquals(2, jdbc.queryForObject("SELECT count(*) FROM sys_domain_membership", Integer.class));
        for (String table : tables) assertEquals(3, jdbc.queryForObject("SELECT count(*) FROM " + table, Integer.class));

        clearInvocations(jdbc, events);
        users.deleteByIds(userIds, "A");
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM sys_domain_membership", Integer.class));
        for (String table : tables) assertEquals(List.of("B"), jdbc.queryForList("SELECT domain_id FROM " + table, String.class));
        var page = events.read(0, 10);
        var removed = page.events().stream().map(PlatformEvents.MemberRemoved.class::cast).toList();
        assertEquals(List.of("alice", "zoe"), removed.stream().map(PlatformEvents.MemberRemoved::userId).toList());
        for (var event : removed) {
            assertEquals("member.removed", event.type());
            assertEquals("A", event.domainId());
            var membership = members.get(event.userId());
            assertEquals(membership.membershipId(), event.membershipId());
            assertEquals(membership.membershipSeq(), event.membershipSeq());
            assertNotNull(Instant.parse(event.occurredAt()));
        }
        assertEquals(removed.getLast().sequence(), page.nextCursor());
        var ordered = inOrder(jdbc, events);
        ordered.verify(events).lockStream();
        ordered.verify(jdbc).queryForList(contains("FOR UPDATE"), eq(String.class), eq("A"), eq("alice"), eq("zoe"));
        ordered.verify(events).appendMemberRemoved("A", members);

        var rejoined = memberships.add("alice", "A", false);
        assertFalse(rejoined.getId().isBlank());
        assertNotEquals(removed.getFirst().membershipId(), rejoined.getId());
        assertTrue(rejoined.getMembershipSeq() > removed.getLast().membershipSeq());

        jdbc.update("INSERT INTO sys_platform_event(event_type, payload) VALUES (?, ?::jsonb)",
                "member.removed", """
                {"domainId":"A","userId":"alice","membershipId":"legacy-membership"}
                """);
        var legacy = (PlatformEvents.MemberRemoved) events.read(Long.parseLong(page.nextCursor()), 10).events().getFirst();
        assertNull(legacy.membershipSeq());
        assertFalse(new ObjectMapper().valueToTree(legacy).has("membershipSeq"));
    }

    @Test
    void columnUpgradeBackfillsExistingRowsAndAdvancesForNewMemberships() {
        var source = new JdbcDataSource();
        source.setURL("jdbc:h2:mem:" + UUID.randomUUID() + ";DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        var jdbc = new JdbcTemplate(source);
        jdbc.execute("CREATE TABLE sys_domain_membership (id VARCHAR(1024) PRIMARY KEY)");
        jdbc.update("INSERT INTO sys_domain_membership (id) VALUES ('old1'), ('old2')");

        var upgrade = new MembershipSeqColumnUpgrade(jdbc);
        upgrade.afterPropertiesSet();
        var existing = jdbc.queryForList("SELECT membership_seq FROM sys_domain_membership ORDER BY id", Long.class);
        assertEquals(2, Set.copyOf(existing).size());
        assertTrue(existing.stream().allMatch(sequence -> sequence > 0));
        upgrade.afterPropertiesSet();
        assertEquals(existing, jdbc.queryForList("SELECT membership_seq FROM sys_domain_membership ORDER BY id", Long.class));

        jdbc.update("INSERT INTO sys_domain_membership (id) VALUES ('new')");
        var next = jdbc.queryForObject("SELECT membership_seq FROM sys_domain_membership WHERE id = 'new'", Long.class);
        assertTrue(existing.stream().allMatch(sequence -> next > sequence));
    }
}
