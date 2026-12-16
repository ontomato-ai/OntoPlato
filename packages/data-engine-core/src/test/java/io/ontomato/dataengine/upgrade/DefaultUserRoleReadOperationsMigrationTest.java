package io.ontomato.dataengine.upgrade;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import java.sql.ResultSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class DefaultUserRoleReadOperationsMigrationTest {
    @Test
    void skipsWhenAuthorizationTablesAreAbsent() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, "sys_role"))
                .thenReturn(false);
        var entryPolicies = mock(ApplicationEntryPolicies.class);

        var migration = new DefaultUserRoleReadOperationsMigration(jdbc, entryPolicies);
        assertEquals(DefaultUserRoleReadOperationsMigration.ID, migration.id());
        migration.run();

        verify(entryPolicies, never()).grantUserReadManagementOperations(anyString(), anyString(), any());
    }

    @Test
    void backfillsOnlyMissingReadOperationsMatchingCurrentlyGrantedUserEntries() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject(eq("SELECT to_regclass(?) IS NOT NULL"), eq(Boolean.class), anyString()))
                .thenReturn(true);
        when(jdbc.query(contains("FROM sys_role r"), any(RowMapper.class))).thenAnswer(invocation -> {
            RowMapper<?> mapper = invocation.getArgument(1);
            var rs1 = mock(ResultSet.class);
            when(rs1.getString("domain_id")).thenReturn("d1");
            when(rs1.getString("role_id")).thenReturn("r-user-1");
            var rs2 = mock(ResultSet.class);
            when(rs2.getString("domain_id")).thenReturn("d2");
            when(rs2.getString("role_id")).thenReturn("r-user-2");
            return List.of(mapper.mapRow(rs1, 0), mapper.mapRow(rs2, 1));
        });
        when(jdbc.queryForList(contains("FROM sys_role_post_rlt rp"), eq(String.class),
                eq("d1"), eq(PolicyTypes.OBJECT), eq("d1"), eq("r-user-1"), eq(PolicyTypes.OBJECT)))
                .thenReturn(List.of("ontology/ontology-playground", "ontology/business-knowledge"));
        when(jdbc.queryForList(contains("management_policy_operation"), eq(String.class),
                eq("d1"), eq(PolicyTypes.MANAGEMENT), eq("d1"), eq("r-user-1")))
                .thenReturn(List.of("business-knowledge.read"));
        when(jdbc.queryForList(contains("FROM sys_role_post_rlt rp"), eq(String.class),
                eq("d2"), eq(PolicyTypes.OBJECT), eq("d2"), eq("r-user-2"), eq(PolicyTypes.OBJECT)))
                .thenReturn(List.of("browser/browser-data"));

        var entryPolicies = mock(ApplicationEntryPolicies.class);
        new DefaultUserRoleReadOperationsMigration(jdbc, entryPolicies).run();

        verify(entryPolicies).grantUserReadManagementOperations("d1", "r-user-1", Set.of("ontology-model.read"));
        verify(entryPolicies, never()).grantUserReadManagementOperations(eq("d2"), eq("r-user-2"), any());
    }
}
