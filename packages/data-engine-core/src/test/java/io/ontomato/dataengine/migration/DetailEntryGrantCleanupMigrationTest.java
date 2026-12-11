package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.applications.BuiltinDetailEntries;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.test.util.ReflectionTestUtils;

class DetailEntryGrantCleanupMigrationTest {

    @Test
    void deletesOnlyEnterGrantsForDeclaredDetailEntriesAndPreservesListsAndTurnEvidence() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, "object_policy_grant"))
                .thenReturn(true);
        when(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, "sys_application"))
                .thenReturn(true);
        when(jdbc.queryForList(anyString(), eq(String.class)))
                .thenReturn(List.of("app-custom/item-detail"));

        var migration = new DetailEntryGrantCleanupMigration(jdbc);
        migration.run();

        var sqlCaptor = ArgumentCaptor.forClass(String.class);
        var argCaptor = ArgumentCaptor.forClass(Object.class);
        verify(jdbc).update(sqlCaptor.capture(), argCaptor.capture());

        String sql = sqlCaptor.getValue();
        assertTrue(sql.contains("DELETE FROM object_policy_grant"));
        assertTrue(sql.contains("target_kind = 'ENTRY'"));
        assertTrue(sql.contains("verb = 'ENTER'"));
        assertTrue(sql.contains("target_key = ANY(?)"));

        var arrayValue = (SqlArrayValue) argCaptor.getValue();
        var targets = Set.of((String[]) ReflectionTestUtils.getField(arrayValue, "elements"));
        assertTrue(targets.containsAll(BuiltinDetailEntries.all()));
        assertTrue(targets.contains("app-custom/item-detail"));
        assertTrue(targets.contains("permissions/permissions-member-detail"));
        assertTrue(targets.contains("browser/browser-object-detail"));
        assertTrue(targets.contains("home/home-object-detail-body"));
        assertTrue(targets.contains("agents/agents-agent-detail"));
        assertTrue(targets.contains("operations/ops-autotest-case-artifact"));
        assertFalse(targets.contains("operations/ops-turn-evidence"));
        assertFalse(targets.contains("permissions/permissions-members"));
        assertFalse(targets.contains("browser/browser-data"));
        assertFalse(targets.contains("home/home"));
        assertFalse(targets.contains("agents/agents-agent-settings"));
        assertEquals(BuiltinDetailEntries.all().size() + 1, targets.size());
    }

    @Test
    void skipsCleanlyWhenObjectPolicyGrantTableDoesNotExist() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, "object_policy_grant"))
                .thenReturn(false);

        new DetailEntryGrantCleanupMigration(jdbc).run();

        verify(jdbc, never()).update(anyString(), any(Object[].class));
    }
}
