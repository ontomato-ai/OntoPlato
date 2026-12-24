package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory.MemberIdentity;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory.Subject;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.Test;

class MemberSubjectDirectoryTest {
    @Test
    void memberIdentitiesReuseTheLegacyDomainMembershipWithoutLoadingRoles() {
        var memberships = mock(SysDomainMembershipDao.class);
        var accounts = mock(SysUserDao.class);
        var permissions = mock(UserPermissionSvc.class);
        var directory = new MemberSubjectDirectory(memberships, accounts, permissions);
        var condition = CSysDomainMembership.builder().domainIdEqual("domain").build();
        var member = SysDomainMembership.builder().userId("alice").domainId("domain").build();
        var deleted = SysDomainMembership.builder().userId("deleted").domainId("domain").build();
        var ids = Set.of("alice", "deleted");
        var alice = new SysUser();
        alice.setId("alice");
        alice.setLoginCode("alice-login");
        alice.setActive(1);
        alice.setEnable(1);
        var disabled = new SysUser();
        disabled.setId("disabled");
        disabled.setLoginCode("disabled-login");
        disabled.setActive(1);
        disabled.setEnable(0);
        when(memberships.queryList(condition)).thenReturn(List.of(member, member, deleted));
        when(accounts.getByIds(ids)).thenReturn(List.of(alice));

        assertEquals(List.of(new MemberIdentity("alice", "alice-login", "alice-login")),
                directory.memberIdentitiesInDomain("domain"));
        verify(memberships).queryList(condition);
        verify(accounts).getByIds(ids);
        var selected = Set.of("alice", "outside");
        var selectedFilter = CSysDomainMembership.builder().domainIdEqual("domain").userIds(selected).build();
        when(memberships.queryList(selectedFilter)).thenReturn(List.of(member));
        when(accounts.getByIds(Set.of("alice"))).thenReturn(List.of(alice));
        assertEquals(List.of(new MemberIdentity("alice", "alice-login", "alice-login")),
                directory.memberIdentitiesInDomain("domain", selected));
        verify(memberships).queryList(selectedFilter);
        verify(accounts).getByIds(Set.of("alice"));
        verifyNoInteractions(permissions);
        when(permissions.getEffectiveRoleIds("alice", "domain")).thenReturn(Set.of("reviewer"));
        when(memberships.queryList(condition)).thenReturn(List.of(
                member,
                SysDomainMembership.builder().userId("disabled").domainId("domain").build(),
                deleted));
        when(accounts.getByIds(Set.of("alice", "disabled", "deleted"))).thenReturn(List.of(alice, disabled));

        assertEquals(List.of(new Subject("alice", "alice-login", "alice-login", Set.of("reviewer"))),
                directory.subjectsInDomain("domain"));
        verify(permissions).getEffectiveRoleIds("alice", "domain");
        verifyNoMoreInteractions(permissions);
    }

    @Test
    void resolvesAnActiveMemberByReferenceWithoutLoadingRoles() {
        var memberships = mock(SysDomainMembershipDao.class);
        var accounts = mock(SysUserDao.class);
        var permissions = mock(UserPermissionSvc.class);
        var directory = new MemberSubjectDirectory(memberships, accounts, permissions);
        var condition = CSysDomainMembership.builder().domainIdEqual("domain").build();
        when(memberships.queryList(condition)).thenReturn(List.of(
                SysDomainMembership.builder().userId("alice").domainId("domain").build(),
                SysDomainMembership.builder().userId("login-collision").domainId("domain").build()));
        var alice = new SysUser();
        alice.setId("alice");
        alice.setLoginCode("alice-login");
        alice.setActive(1);
        alice.setEnable(1);
        var collision = new SysUser();
        collision.setId("login-collision");
        collision.setLoginCode("alice");
        collision.setActive(1);
        collision.setEnable(1);
        when(accounts.getByIds(Set.of("alice", "login-collision"))).thenReturn(List.of(alice, collision));

        assertEquals(Optional.of(new MemberIdentity("alice", "alice-login", "alice-login")),
                directory.activeMemberByReference("domain", "alice"));
        assertEquals(Optional.of(new MemberIdentity("alice", "alice-login", "alice-login")),
                directory.activeMemberByReference("domain", "ALICE-LOGIN"));
        assertEquals(Optional.empty(), directory.activeMemberByReference("domain", "missing"));
        verifyNoInteractions(permissions);
    }
}
