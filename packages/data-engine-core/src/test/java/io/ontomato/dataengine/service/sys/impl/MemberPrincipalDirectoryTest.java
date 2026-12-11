package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory.PrincipalOption;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class MemberPrincipalDirectoryTest {
    @Test void resolvesPrincipalAndRoleNamesAndSearchesDomainMembersAndRoles() {
        var db = mock(JdbcTemplate.class);
        var lookup = new MemberPrincipalDirectory(db);

        when(db.queryForList("SELECT u.id, u.user_name, u.login_code FROM sys_user u JOIN sys_domain_membership m ON m.user_id=u.id "
                + "WHERE m.domain_id=? AND u.id IN (?,?,?)", new Object[]{"domain", "u1", "u2", "foreign"}))
            .thenReturn(java.util.List.of(
                java.util.Map.of("id", "u1", "user_name", "Alice", "login_code", "alice"),
                java.util.Map.of("id", "u2", "user_name", "", "login_code", "bob")));
        assertEquals(java.util.Map.of("u1", "Alice", "u2", "bob"),
            lookup.principalNames("domain", java.util.List.of("u1", "u2", "foreign")));

        when(db.queryForList("SELECT id, role_name, role_type FROM sys_role WHERE domain_id=? AND id IN (?)", new Object[]{"domain", "r1"}))
            .thenReturn(java.util.List.of(java.util.Map.of("id", "r1", "role_name", "Admin", "role_type", 0)));
        assertEquals(java.util.Map.of("r1", "Admin"), lookup.roleNames("domain", java.util.List.of("r1")));

        when(db.queryForList(org.mockito.ArgumentMatchers.startsWith(
                "SELECT id, role_name FROM sys_role WHERE domain_id=? AND COALESCE(role_type,0)<>? ORDER BY"),
            org.mockito.ArgumentMatchers.eq("domain"),
            org.mockito.ArgumentMatchers.eq(io.ontomato.dataengine.service.authorization.DomainMemberPolicy.ROLE_TYPE),
            org.mockito.ArgumentMatchers.eq(20)))
            .thenReturn(java.util.List.of(java.util.Map.of("id", "r1", "role_name", "Admin")));
        assertEquals(java.util.List.of(new PrincipalOption("r1", "Admin")),
            lookup.searchRoles("domain", "", 20));
    }
}
