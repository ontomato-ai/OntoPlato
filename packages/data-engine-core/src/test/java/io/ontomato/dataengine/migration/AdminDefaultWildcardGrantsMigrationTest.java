package io.ontomato.dataengine.migration;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AdminDefaultWildcardGrantsMigration;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.sql.ResultSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

class AdminDefaultWildcardGrantsMigrationTest {
    @Test
    void namedCustomizedPoliciesStayUntouchedAndOnlyNewDefaultsReceiveWildcardsOnce() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var posts = mock(PostSvc.class);
        var links = mock(SysRolePostRltDao.class);
        var store = mock(JdbcAuthorizationStore.class);
        var tx = mock(TransactionTemplate.class);
        var runner = new DataEngineMigrationRunner();
        ReflectionTestUtils.setField(runner, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(runner, "transactions", tx);
        doAnswer(call -> {
            call.<java.util.function.Consumer<org.springframework.transaction.TransactionStatus>>getArgument(0)
                    .accept(mock(org.springframework.transaction.TransactionStatus.class));
            return null;
        }).when(tx).executeWithoutResult(any());

        var admin = mock(ResultSet.class);
        when(admin.getString("domain_id")).thenReturn("d");
        when(admin.getString("id")).thenReturn("admin");
        when(jdbc.query(contains("role_type = 1"), any(RowMapper.class))).thenAnswer(call ->
                List.of(call.<RowMapper<?>>getArgument(1).mapRow(admin, 0)));
        var created = new java.util.ArrayList<SysPost>();
        when(posts.createPresetPolicy(any())).thenAnswer(call -> {
            SysPost post = call.getArgument(0);
            created.add(post);
            return "new-" + post.getPostType();
        });

        var granted = new LinkedHashSet<ObjectGrant>();
        doAnswer(call -> granted.add(call.getArgument(0))).when(store).grantObject(any());
        var applied = new AtomicInteger();
        String id = AdminDefaultWildcardGrantsMigration.ID;
        when(jdbc.queryForObject("SELECT count(*) FROM data_engine_migration WHERE id = ?", Integer.class, id))
                .thenAnswer(call -> applied.get());
        when(jdbc.update("INSERT INTO data_engine_migration (id) VALUES (?)", id))
                .thenAnswer(call -> applied.incrementAndGet());

        var authorizationPolicies = mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class);
        var migration = new AdminDefaultWildcardGrantsMigration(jdbc, posts, links, store, authorizationPolicies);
        var selection = List.of(new DataEngineMigrationRunner.Selection(id, () -> migration));
        runner.runSelected(selection);

        verify(links).insert(argThat(link -> "admin".equals(link.getRoleId())
                && ("new-" + PolicyTypes.OBJECT).equals(link.getPostId())));
        verify(links).insert(argThat(link -> "admin".equals(link.getRoleId())
                && ("new-" + PolicyTypes.BUSINESS_DATA).equals(link.getPostId())));
        verify(links).insert(argThat(link -> "admin".equals(link.getRoleId())
                && ("new-" + PolicyTypes.MANAGEMENT).equals(link.getPostId())));
        verify(authorizationPolicies).restoreManagementOperations("d", "new-" + PolicyTypes.MANAGEMENT, List.of("*"));
        verify(authorizationPolicies, never()).restoreManagementOperations(eq("d"), eq("custom-management"), anyList());
        verify(jdbc, never()).update(startsWith("UPDATE sys_post"), any(), any());
        assertTrue(created.stream().anyMatch(post -> "All Data Permissions".equals(post.getPostName())
                && PolicyTypes.isFullData(post.getPostType(), post.getFullData())));
        assertTrue(granted.stream().allMatch(grant -> ("new-" + PolicyTypes.OBJECT).equals(grant.policyId())));
        var revoked = new ObjectGrant("new-" + PolicyTypes.OBJECT, new ObjectTarget("d", Kind.AGENT, "*"), Verb.EDIT, null);
        assertTrue(granted.remove(revoked));

        runner.runSelected(selection);
        assertFalse(granted.contains(revoked));
        assertEquals(1, applied.get());
    }
}
