package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.UserDetail;

class DomainAdminPermissionTest {

    @Test
    void administratorRoleIsBoundToItsDomain() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.roleDao.insert(adminRole("admin-a", "A"));
        f.roleSvc.addUserRolesRlt("alice", Set.of("admin-a"), "A");

        assertTrue(f.permissions.resolveRoles("alice", "A").administrator());
        assertFalse(f.permissions.resolveRoles("alice", "B").administrator());
    }

    @Test
    void organizationGrantedAdminRoleTakesEffect() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.roleDao.insert(adminRole("admin-b", "B"));
        f.units.records().add(SysOrgUnit.builder().id("org-b").domainId("B").parentId("0").name("org-b").build());
        f.orgMembers.records().add(SysOrgMembership.builder().id("member-1").domainId("B").orgId("org-b").userId("only-b").build());
        SysOrgPosition position = new SysOrgPosition();
        position.setId("pos-1"); position.setDomainId("B"); position.setOrgId("org-b"); position.setName("manager");
        f.positions.records().add(position);
        SysOrgPositionAssignment assignment = new SysOrgPositionAssignment();
        assignment.setId("assign-1"); assignment.setDomainId("B"); assignment.setPositionId("pos-1"); assignment.setUserId("only-b");
        f.assignments.records().add(assignment);
        f.orgGrants.records().add(SysOrgRoleGrant.builder().id("grant-1").domainId("B")
                .grantType(SysOrgRoleGrant.POSITION).sourceId("pos-1").roleId("admin-b").build());

        assertTrue(f.permissions.resolveRoles("only-b", "B").administrator());
    }

    @Test
    void adminRoleOfAnotherDomainDoesNotLeak() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.roleDao.insert(adminRole("admin-a", "A"));
        f.roleSvc.addUserRolesRlt("alice", Set.of("admin-a"), "A");

        assertFalse(f.permissions.resolveRoles("alice", "B").administrator());
    }

    @Test
    void effectiveViewShowsTheAdministratorRoleInItsOwnDomain() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.roleDao.insert(adminRole("admin-a", "A"));
        f.roleSvc.addUserRolesRlt("alice", Set.of("admin-a"), "A");
        assertTrue(f.permissions.getEffectivePermissionView("alice", "A").effectiveRoles().stream()
                .anyMatch(role -> "admin-a".equals(role.getId())));
        assertFalse(f.permissions.getEffectivePermissionView("alice", "B").effectiveRoles().stream()
                .anyMatch(role -> "admin-a".equals(role.getId())));
    }

    private static SysRole adminRole(String id, String domainId) {
        SysRole role = new SysRole();
        role.setId(id); role.setRoleName("admin"); role.setDomainId(domainId); role.setRoleType(1);
        return role;
    }

}
