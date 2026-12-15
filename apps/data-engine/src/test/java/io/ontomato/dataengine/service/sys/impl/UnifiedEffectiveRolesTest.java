package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrant;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class UnifiedEffectiveRolesTest {

  @Test
  void implicitDomainMemberRoleIsExpandedOnceForStepAdmissionDirectoryAndAuthorization() throws Exception {
    OrganizationWorld world = OrganizationWorld.staffed();
    SysRole domainMember = new SysRole();
    domainMember.setId("r-domain-member-a");
    domainMember.setDomainId("A");
    domainMember.setRoleName(DomainMemberPolicy.ROLE_NAME);
    domainMember.setRoleType(DomainMemberPolicy.ROLE_TYPE);
    world.roles.records().add(domainMember);

    // emp2 has no direct role and holds org role "staff"; boss has no direct or org roles at all.
    var bossRoles = world.permissions.resolveRoles("boss", "A");
    assertTrue(bossRoles.effectiveRoleIds().contains("r-domain-member-a"));
    assertTrue(bossRoles.implicitRoleIds().contains("r-domain-member-a"));
    assertFalse(bossRoles.directRoleIds().contains("r-domain-member-a"));
    assertEquals(Set.of("sales"), world.permissions.getRoleOrganizationRoots("boss", "A", "r-domain-member-a"));
    assertTrue(world.permissions.getRoleList("boss", "A").contains(DomainMemberPolicy.ROLE_NAME));

    // AuthorizationSubjects reads the same expansion without re-querying DomainMemberPolicy.
    var subjects = new AuthorizationSubjects(world.permissions, world.organization);
    var authRoles = subjects.resolveRoles("A", "boss");
    assertEquals(bossRoles.effectiveRoleIds(), authRoles.effectiveRoleIds());
    assertEquals(Set.of("sales"), authRoles.rootsForRole("r-domain-member-a"));

    // Runtime step admission recognizes domain_member with both ALL and relative organization scopes.
    var stepGrants = mock(WorkflowStepGrantDao.class);
    when(stepGrants.forActiveVersion("A", "wf-feedback", 1)).thenReturn(List.of(
        new WorkflowStepGrantDao.Entry(
            new WorkflowStepGrant("A", "wf-feedback", 1, 1, "r-domain-member-a", "act-submit", GrantScope.ALL),
            true),
        new WorkflowStepGrantDao.Entry(
            new WorkflowStepGrant("A", "wf-feedback", 1, 2, "r-domain-member-a", "act-dept",
                new GrantScope(GrantScope.Kind.self_organization, "Feedback", "dept")),
            true)));
    var lookup = new MemberCapabilityGrantLookup(world.permissions, stepGrants, world.organization);
    var admissions = lookup.stepAdmissions("boss", "A", "wf-feedback", 1);
    assertTrue(admissions.get(1).admitted());
    assertTrue(admissions.get(1).unrestricted());
    assertTrue(admissions.get(2).admitted());
    assertEquals(
        world.organization.codesFromRoots(Set.of("sales"), OrganizationScope.SELF_ORGANIZATION, "A"),
        admissions.get(2).matches().getFirst().values());

    // MemberSubjectDirectory returns domain_member in every active member's roleIds and skips disabled users.
    world.users.records().stream()
        .filter(u -> "opsEmp".equals(u.getId()))
        .findFirst().orElseThrow()
        .setEnable(0);
    var directory = new MemberSubjectDirectory(
        world.domainMembers.proxy(io.ontomato.dataengine.dao.sys.SysDomainMembershipDao.class),
        world.users.proxy(io.ontomato.dataengine.dao.sys.SysUserDao.class),
        world.permissions);
    var domainSubjects = directory.subjectsInDomain("A");
    assertTrue(domainSubjects.stream().anyMatch(s -> "boss".equals(s.id()) && s.roleIds().contains("r-domain-member-a")));
    assertTrue(domainSubjects.stream().noneMatch(s -> "opsEmp".equals(s.id())));
  }
}
