package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import io.ontomato.dataengine.controller.DomainEnterpriseController;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.impl.DomainSvcImpl.DomainAdminSummary;
import io.ontomato.dataengine.service.impl.DomainSvcImpl.DomainWithAdmins;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

class DomainListWithAdminsTest {

    @Test
    void superAdminGetsDomainsWithAdminsIncludingEmptyForDomainWithoutAdmin() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.memberships.add("admin-a", "A", true);

        String superAdminToken = f.login("superAdmin", null);
        f.request(superAdminToken, "/domain/listWithAdmins");

        List<DomainWithAdmins> list = f.domainSvc.listWithAdmins();
        assertEquals(2, list.size());

        DomainWithAdmins domainA = list.get(0);
        assertEquals("A", domainA.id());
        assertEquals("A", domainA.name());
        assertEquals("", domainA.description());
        assertEquals(1, domainA.admins().size());
        DomainAdminSummary adminA = domainA.admins().get(0);
        assertEquals("admin-a", adminA.id());
        assertEquals("admin-a", adminA.loginCode());
        assertEquals("admin-a", adminA.userName());

        DomainWithAdmins domainB = list.get(1);
        assertEquals("B", domainB.id());
        assertEquals("B", domainB.name());
        assertEquals("", domainB.description());
        assertEquals(List.of(), domainB.admins());
    }

    @Test
    void disabledAdminUserNotListed() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();

        // 1. Add a disabled admin to domain B (which had no admin)
        SysUser disabledUser = new SysUser();
        disabledUser.setId("disabled-admin");
        disabledUser.setLoginCode("disabled-admin");
        disabledUser.setUserName("Disabled Admin");
        disabledUser.setActive(1);
        disabledUser.setEnable(0);
        f.userDao.insert(disabledUser);

        f.memberDao.insert(SysDomainMembership.builder()
                .userId("disabled-admin").domainId("B").isAdmin(1).build());

        // 2. Disable existing admin-a of domain A
        SysUser adminA = f.userDao.getById("admin-a");
        adminA.setEnable(0);
        f.userDao.update(adminA.getId(), adminA);

        String superAdminToken = f.login("superAdmin", null);
        f.request(superAdminToken, "/domain/listWithAdmins");

        List<DomainWithAdmins> list = f.domainSvc.listWithAdmins();
        DomainWithAdmins domainA = list.stream().filter(d -> "A".equals(d.id())).findFirst().orElseThrow();
        assertTrue(domainA.admins().isEmpty());

        DomainWithAdmins domainB = list.stream().filter(d -> "B".equals(d.id())).findFirst().orElseThrow();
        assertTrue(domainB.admins().isEmpty());
    }

    @Test
    void userWithAdminRoleButNotBuiltInAdminNotListed() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();

        f.memberships.add("alice", "B", false);
        SysRole adminRole = new SysRole();
        adminRole.setId("role-admin-b");
        adminRole.setRoleName("admin");
        adminRole.setRoleType(1);
        adminRole.setDomainId("B");
        f.roleDao.insert(adminRole);
        f.roleSvc.addUserRolesRlt("alice", Set.of("role-admin-b"), "B");

        String superAdminToken = f.login("superAdmin", null);
        f.request(superAdminToken, "/domain/listWithAdmins");

        List<DomainWithAdmins> list = f.domainSvc.listWithAdmins();
        DomainWithAdmins domainB = list.stream().filter(d -> "B".equals(d.id())).findFirst().orElseThrow();
        assertEquals(List.of(), domainB.admins());
    }

    @Test
    void nonSuperAdminCallRejected() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.memberships.add("admin-a", "A", true);
        f.memberships.add("alice", "A", false);

        String aliceToken = f.login("alice", "A");
        f.request(aliceToken, "/domain/listWithAdmins");
        assertThrows(ServiceException.class, () -> f.domainSvc.listWithAdmins());

        String adminToken = f.login("admin-a", "A");
        f.request(adminToken, "/domain/listWithAdmins");
        assertThrows(ServiceException.class, () -> f.domainSvc.listWithAdmins());

        f.request(null, "/domain/listWithAdmins");
        assertThrows(ServiceException.class, () -> f.domainSvc.listWithAdmins());
    }

    @Test
    void controllerEndpointReturnsSuccessEnvelopeAndExposesApi() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.memberships.add("admin-a", "A", true);

        DomainEnterpriseController controller = new DomainEnterpriseController(f.domainSvc);

        String superAdminToken = f.login("superAdmin", null);
        f.request(superAdminToken, "/domain/listWithAdmins");

        R<List<DomainWithAdmins>> response = controller.listWithAdmins();
        assertTrue(response.isSuccess());
        assertEquals(200, response.getCode());
        assertEquals(2, response.getData().size());
        assertEquals(1, response.getData().get(0).admins().size());
        assertEquals("admin-a", response.getData().get(0).admins().get(0).id());

        // Api permission check allows superAdmin

        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
        mvc.perform(post("/domain/listWithAdmins"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data[0].id").value("A"))
                .andExpect(jsonPath("$.data[0].admins[0].id").value("admin-a"))
                .andExpect(jsonPath("$.data[0].admins[0].loginCode").value("admin-a"))
                .andExpect(jsonPath("$.data[0].admins[0].userName").value("admin-a"))
                .andExpect(jsonPath("$.data[1].id").value("B"))
                .andExpect(jsonPath("$.data[1].admins").isEmpty());

        // Api permission check rejects non-superAdmin
        String aliceToken = f.login("alice", "A");
        f.request(aliceToken, "/domain/listWithAdmins");
        assertThrows(ServiceException.class, controller::listWithAdmins);
    }
}
