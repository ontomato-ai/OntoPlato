package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.*;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import java.util.List;
import org.junit.jupiter.api.Test;

class MemberOrganizationDirectoryTest {
    @Test void preservesOrganizationKeysAndIncludesScopeOnlyGrants() {
        var organization = mock(OrganizationSvc.class);
        when(organization.getSnapshot("domain")).thenReturn(new OrganizationSnapshot(
            List.of(SysOrgUnit.builder().id("root").name("Root").code("ROOT").build(),
                SysOrgUnit.builder().id("child").name("Child").code("CHILD").parentId("root").build()),
            List.of(SysOrgMembership.builder().userId("user").orgId("child").build()),
            List.of(SysOrgPosition.builder().id("post").name("Post").orgId("child").build()),
            List.of(SysOrgPositionAssignment.builder().userId("user").positionId("post").build()),
            List.of(
                SysOrgRoleGrant.builder().grantType("position").sourceId("post").roleId("role-a").build(),
                SysOrgRoleGrant.builder().grantType("position").sourceId("post").roleId("role-b").build()),
            List.of(SysOrgGrantScope.builder().grantType("subtree").sourceId("root").build())));

        assertEquals(new Snapshot(
            List.of(new Unit("root", "Root", "ROOT", "0"), new Unit("child", "Child", "CHILD", "root")),
            List.of(new Position("post", "Post", "child")),
            List.of(new Membership("user", "child")),
            List.of(new PositionAssignment("user", "post")),
            List.of(new Grant("position:post", "position", "post", List.of("role-a", "role-b")),
                new Grant("subtree:root", "subtree", "root", List.of()))),
            new MemberOrganizationDirectory(organization).snapshot("domain"));
    }
}
