package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class AgentExecutionPermissionTest {
    @Test void executorUsesItsOwnCurrentDomainRolesAndNeverTheInitiators() throws Exception {
        var f=new DomainIdentityContractTest.Fixture();
        String adminToken = f.login("admin-a","A");
        f.request(adminToken,"/api/a");
        assertEquals(Set.of("role-a"),f.permissions.getEffectiveRoleIds("alice","A"));

        f.roleSvc.deleteUserRoleByUserIds(Set.of("alice"),"A");
        assertTrue(f.permissions.getEffectiveRoleIds("alice","A").isEmpty());
        assertFalse(f.permissions.getDataPermission("alice","A").isFullData());
        f.login("superAdmin",null);
        f.userSvc.setGlobalUserEnabled("alice",false);
        f.request(adminToken,"/api/a");
        assertThrows(Exception.class,()->f.permissions.getEffectiveRoleIds("alice","A"));
    }
    @Test void subjectAttributesUseTheExecutorAccountWithoutBorrowingInitiatorFacts() {
        var dao=mock(io.ontomato.dataengine.dao.sys.SysUserDao.class);
        var service=mock(io.ontomato.dataengine.service.sys.UserSvc.class);
        var organizations=mock(io.ontomato.dataengine.service.sys.OrganizationSvc.class);
        var lookup=new MemberSubjectAttributeLookup(dao,service,organizations,io.ontomato.dataengine.test.NoDerivedAttributes.sources());
        var account=new io.ontomato.dataengine.dao.sys.SysUser();account.setId("executor");account.setEmail("executor@example.test");
        var executor=mock(io.ontomato.dataengine.core.bean.User.class);when(executor.getId()).thenReturn("executor");when(executor.getDomainId()).thenReturn("domain");
        when(dao.getById("executor")).thenReturn(account);
        when(service.getPermissionAttributes(List.of("executor"),"domain")).thenReturn(java.util.Map.of("executor",java.util.Map.of("department",List.of("sales"))));
        assertEquals("executor",lookup.attribute(executor,"account","id"));
        assertEquals("executor@example.test",lookup.attribute(executor,"account","email"));
        assertEquals(List.of("sales"),lookup.attribute(executor,"principal","department"));
    }
}
