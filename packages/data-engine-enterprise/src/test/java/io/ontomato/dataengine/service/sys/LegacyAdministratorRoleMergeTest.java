package io.ontomato.dataengine.service.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.startsWith;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.Arrays;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentMatchers;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class LegacyAdministratorRoleMergeTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final PlatformTransactionManager manager = mock(PlatformTransactionManager.class);
    private final LegacyAdministratorRoleMerge merge =
            new LegacyAdministratorRoleMerge(jdbc, new TransactionTemplate(manager));

    @BeforeEach
    void duplicateInOneDomain() {
        when(manager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        when(jdbc.queryForList(startsWith("SELECT r.domain_id FROM sys_role"), eq(String.class)))
                .thenReturn(List.of("domain"));
        when(jdbc.queryForList(contains("ORDER BY create_time NULLS LAST, id COLLATE \"C\""),
                eq(String.class), eq("domain"))).thenReturn(List.of("keeper", "retired"));
    }

    @Test
    void preservesExistingLinksAndMovesSourceOnlyLinksBeforeDeletingRole() {
        when(jdbc.queryForList(startsWith("SELECT id, user_id FROM"), eq("keeper")))
                .thenReturn(List.of(Map.of("id", "kept-member", "user_id", "shared")));
        when(jdbc.queryForList(startsWith("SELECT id, user_id FROM"), eq("retired")))
                .thenReturn(List.of(Map.of("id", "redundant-member", "user_id", "shared"),
                        Map.of("id", "moved-member", "user_id", "unique")));
        when(jdbc.queryForList(startsWith("SELECT id, post_id FROM"), eq("retired")))
                .thenReturn(List.of(Map.of("id", "moved-policy", "post_id", "policy")));
        when(jdbc.queryForList(startsWith("SELECT id, domain_id, grant_type, source_id FROM"), eq("keeper")))
                .thenReturn(List.of(grant("kept-grant", "position")));
        when(jdbc.queryForList(startsWith("SELECT id, domain_id, grant_type, source_id FROM"), eq("retired")))
                .thenReturn(List.of(grant("redundant-grant", "position"), grant("moved-grant", "organization")));
        when(jdbc.queryForObject(startsWith("SELECT COUNT(*)"), eq(Long.class), eq("retired"))).thenReturn(0L);
        when(jdbc.update(startsWith("DELETE FROM sys_role WHERE"), eq("retired"), eq("domain"))).thenReturn(1);

        var result = merge.run();

        assertFalse(result.blocked());
        var domain = result.domains().getFirst();
        assertEquals("keeper", domain.kept());
        assertEquals(List.of("retired"), domain.removed());
        assertEquals(Map.of("sys_role_user_rlt", new LegacyAdministratorRoleMerge.LinkCounts(1, 1),
                "sys_role_post_rlt", new LegacyAdministratorRoleMerge.LinkCounts(1, 0),
                "sys_org_role_grant", new LegacyAdministratorRoleMerge.LinkCounts(1, 1)), domain.links());
        var ordered = inOrder(jdbc, manager);
        ordered.verify(jdbc).batchUpdate(startsWith("UPDATE sys_role_user_rlt"),
                singleRow("keeper", "moved-member", "retired"));
        ordered.verify(jdbc).batchUpdate(startsWith("DELETE FROM sys_role_user_rlt"),
                singleRow("redundant-member", "retired"));
        ordered.verify(jdbc).batchUpdate(startsWith("UPDATE sys_role_post_rlt"),
                singleRow("keeper", "moved-policy", "retired"));
        ordered.verify(jdbc).batchUpdate(startsWith("UPDATE sys_org_role_grant"),
                singleRow("keeper", "moved-grant", "retired"));
        ordered.verify(jdbc).batchUpdate(startsWith("DELETE FROM sys_org_role_grant"),
                singleRow("redundant-grant", "retired"));
        ordered.verify(jdbc).update(startsWith("DELETE FROM sys_role WHERE"), eq("retired"), eq("domain"));
        ordered.verify(manager).commit(any());
    }

    @Test
    void reportsPolicyConflictsBeforeChangingTheDomain() {
        var conflict = new LegacyAdministratorRoleMerge.PolicyConflict("link", "retired", "policy", 1, 2);
        when(jdbc.query(startsWith("SELECT rp.id"), ArgumentMatchers
                .<RowMapper<LegacyAdministratorRoleMerge.PolicyConflict>>any(), eq("domain")))
                .thenReturn(List.of(conflict));

        var result = merge.run();

        assertTrue(result.blocked());
        assertEquals(List.of(conflict), result.domains().getFirst().policyConflicts());
        assertTrue(result.domains().getFirst().removed().isEmpty());
        verify(jdbc, never()).batchUpdate(anyString(), ArgumentMatchers.<Object[]>anyList());
        verify(jdbc, never()).update(startsWith("DELETE FROM sys_role WHERE"), anyString(), anyString());
    }

    private static Map<String, Object> grant(String id, String type) {
        return Map.of("id", id, "domain_id", "domain", "grant_type", type, "source_id", "shared");
    }

    private static List<Object[]> singleRow(Object... values) {
        return argThat(rows -> rows.size() == 1 && Arrays.equals(rows.getFirst(), values));
    }
}
