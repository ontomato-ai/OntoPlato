package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.identity.SaTokenIdentityService;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.panelreads.WorkbenchPanelReadsController;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SpringBeanUtil;
import io.ontomato.dataengine.util.SystemUtils;
import io.ontomato.dataengine.util.SaTokenSession;

/** Credential/session/service boundaries, with synthetic persistence and no external services. */
class AuthorizationCacheTest {

    @Test
    void eachRequestSharesRolesWithoutWritingTokenState() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        f.request(token, "/api/a");
        var session = StpUtil.stpLogic.getTokenSessionByToken(token, false);
        var before = new java.util.HashMap<>(session.getDataMap());
        var current = SystemUtils.getCurUser();
        var first = f.permissions.resolveRoles("alice", "A");

        assertTrue(StpUtil.hasRole("role-a"));
        assertFalse(StpUtil.hasRole("role-b"));
        assertEquals("A", current.getDomainId());
        assertSame(current, SystemUtils.getCurUser());
        assertSame(first, f.permissions.resolveRoles("alice", "A"));
        assertEquals(before, session.getDataMap());

        f.request(token, "/api/a");
        assertNotSame(current, SystemUtils.getCurUser());
        assertNotSame(first, f.permissions.resolveRoles("alice", "A"));
    }

    @Test
    void aVerifiedApiKeyIdentifiesOnlyTheRequestAndKeepsItsExecutionDeadline() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String key = f.userSvc.createApiKey("alice", "A", "test").apiKey();
        f.request(null, "/api/a");
        var request = ((ServletRequestAttributes) RequestContextHolder.currentRequestAttributes()).getRequest();
        var member = f.userSvc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(key));
        ApiKeyRequest.bind(request, member, 300);

        var membershipLookup = mock(DomainMembershipSvc.class);
        var identity = new SaTokenIdentityService(f.permissions, membershipLookup);
        assertSame(member, identity.verifyWorkbenchPanelViewer());
        assertEquals(Set.of("role-a"), f.permissions.getEffectiveRoleIds("alice", "A"));
        assertSame(member, f.permissions.restoreLoginUser("alice", "A"));
        identity.requireQueryAccess("alice", "A");
        verifyNoInteractions(membershipLookup);

        User current = identity.getCurrentUser();
        assertEquals("alice", current.getId());
        assertEquals("A", current.getDomainId());
        assertFalse(StpUtil.isLogin());
        assertNull(StpUtil.getSessionByLoginId("alice", false));
        assertTrue(identity.getCurrentCredentialExpiresAt() > System.currentTimeMillis());
        assertEquals(identity.getCurrentCredentialExpiresAt(), ApiKeyRequest.current().expiresAt());

        f.request(null, "/api/a");
        assertNull(identity.getCurrentUser());

        // Default SSOProps disables synthetic API key expiry so long-running API-key turns are bounded only by live key revocation.
        var defaultProps = new io.ontomato.dataengine.config.SSOProps();
        assertEquals(-1, defaultProps.getApiKeySessionTimeout());
        var unboundedReq = ((ServletRequestAttributes) RequestContextHolder.currentRequestAttributes()).getRequest();
        ApiKeyRequest.bind(unboundedReq, member, defaultProps.getApiKeySessionTimeout());
        assertNull(identity.getCurrentCredentialExpiresAt());
        assertSame(member, identity.verifyWorkbenchPanelViewer());
    }

    @Test
    void panelQueryAdmissionReusesTheVerifiedSessionMember() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        var membershipLookup = mock(DomainMembershipSvc.class);
        var identity = new SaTokenIdentityService(f.permissions, membershipLookup);
        f.request(token, WorkbenchPanelReadsController.PATH);
        var viewer = identity.verifyWorkbenchPanelViewer();
        assertEquals("alice", viewer.getId());
        assertEquals("A", viewer.getDomainId());
        assertSame(viewer, f.permissions.restoreLoginUser("alice", "A"));
        identity.requireQueryAccess("alice", "A");
        verifyNoInteractions(membershipLookup);

        f.userDao.getById("alice").setEnable(0);
        f.request(token, WorkbenchPanelReadsController.PATH);
        assertNull(identity.verifyWorkbenchPanelViewer());
    }

    @Test
    void administrationComesFromEffectiveDomainRolesOrSuperAdministrator() throws Exception {
        var world = new OrganizationWorld();
        world.join("emp1", "sales");
        for (var role : world.roles.records()) {
            if (List.of("staff", "bStaff").contains(role.getId())) role.setRoleType(1);
        }
        world.directRoles.records().add(SysRoleUserRlt.builder().id("foreign-role")
                .userId("emp1").roleId("bStaff").build());
        world.directRoles.records().add(SysRoleUserRlt.builder().id("direct-admin")
                .userId("emp2").roleId("staff").build());
        world.domainMembers.records().stream().filter(member -> member.getUserId().equals("emp3"))
                .findFirst().orElseThrow().setIsAdmin(1);
        world.users.records().add(DomainIdentityContractTest.account(SystemUtils.SUPER_ADMIN));

        var members = mock(DomainMemberPolicy.class);
        when(members.require("A")).thenReturn(new PolicyRef("member", "policy", PolicyKind.OBJECT));
        var subjects = new AuthorizationSubjects(world.permissions, world.organization, members);

        var inherited = subjects.resolveRoles("A", "emp1");
        assertTrue(inherited.administrator());

        var assigned = subjects.resolveRoles("A", "emp2");
        assertTrue(assigned.administrator());

        var builtIn = subjects.resolveRoles("A", "emp3");
        assertFalse(builtIn.administrator());
        assertTrue(subjects.resolveRoles(null, SystemUtils.SUPER_ADMIN).administrator());
    }

    @Test
    void roleChangesInvalidateAlreadyWarmedTokensWithoutLoggingThemOut() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String a = f.login("alice", "A");
        String b = f.login("alice", "B");
        assertEquals("A", SaTokenSession.getUserByToken(a).getDomainId());
        assertEquals("B", SaTokenSession.getUserByToken(b).getDomainId());
        f.roleSvc.replaceRoleUserRlt("role-a", Set.of(), "A");
        f.request(a, "/api/a");
        assertTrue(StpUtil.isLogin());
        assertFalse(StpUtil.hasRole("role-a"));
        f.request(b, "/api/b");
        assertTrue(StpUtil.hasRole("role-b"));
    }

    @Test
    void explicitRefreshRechecksPersistedIdentity() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        f.request(token, "/user/refreshCurUserPermission");
        assertEquals("alice", SystemUtils.getCurUser().getUserName());
        // Simulates an identity update before an explicit refresh.
        f.userDao.getById("alice").setUserName("Updated");
        assertEquals("Updated", f.permissions.refreshCurUserPermission().getUserName());
        f.userDao.getById("alice").setEnable(0);
        assertNull(f.permissions.refreshCurUserPermission());
        assertNull(SystemUtils.getCurUser());
    }

    @Test
    void failedManagementWriteInvalidatesAnyPartiallyChangedPermissions() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        f.request(token, "/api/a");
        assertTrue(StpUtil.hasRole("role-a"));
        var bindings = spy(f.roleUsers.proxy(SysRoleUserRltDao.class));
        doThrow(new IllegalStateException("synthetic insert failure")).when(bindings).insertBatch(any());
        var roles = new RoleSvcImpl(f.userDao, f.roleDao, bindings,
                f.rolePosts.proxy(SysRolePostRltDao.class), f.posts.proxy(SysPostDao.class),
                f.orgGrants.proxy(SysOrgRoleGrantDao.class), f.memberships, f.memberDao);
        assertThrows(IllegalStateException.class,
                () -> roles.replaceRoleUserRlt("role-a", Set.of("admin-a"), "A"));
        f.request(token, "/api/a");
        assertFalse(StpUtil.hasRole("role-a"));
    }

    @Test
    void lateOldComputationCannotMakeRevokedPermissionsCurrentAgain() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        var permissions = spy(f.permissions);
        var computed = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        try (var context = services(f.userSvc, permissions)) {
            doAnswer(call -> {
                User result = (User) call.callRealMethod();
                computed.countDown();
                assertTrue(release.await(5, TimeUnit.SECONDS));
                return result;
            }).when(permissions).restoreLoginUser("alice", "A");
            var oldRequest = CompletableFuture.supplyAsync(() -> SaTokenSession.getUserByToken(token));
            try {
                assertTrue(computed.await(5, TimeUnit.SECONDS));
                f.roleSvc.replaceRoleUserRlt("role-a", Set.of(), "A");
            } finally {
                release.countDown();
            }
            assertTrue(((UserDetail) oldRequest.get(5, TimeUnit.SECONDS)).getRoles().contains("role-a"));
            f.request(token, "/api/a");
            assertFalse(StpUtil.hasRole("role-a"));
        }
    }

    @Test
    void aRequestCannotReuseItsCachedPermissionsForAnotherDomain() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        var token = f.login("alice", "A");
        f.request(token, "/api/a");
        assertTrue(StpUtil.hasRole("role-a"));
        assertEquals(Set.of("role-b"), f.permissions.getEffectiveRoleIds("alice", "B"));
    }

    @Test
    void capturedOwnerChecksNeedNoLoginAndObservePermissionChanges() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        f.request(null, "/background-task");
        assertFalse(StpUtil.isLogin());
        assertEquals(Set.of("role-a"), f.permissions.getEffectiveRoleIds("alice", "A"));
        f.roleSvc.replaceRoleUserRlt("role-a", Set.of(), "A");
        assertTrue(f.permissions.getEffectiveRoleIds("alice", "A").isEmpty());
        assertFalse(StpUtil.isLogin());
    }

    private static GenericApplicationContext services(UserSvc users, UserPermissionSvc permissions) {
        var context = new GenericApplicationContext();
        context.getBeanFactory().registerSingleton("userSvc", users);
        context.getBeanFactory().registerSingleton("permissions", permissions);
        context.getBeanFactory().registerSingleton("identityService", new SaTokenIdentityService(permissions, mock(DomainMembershipSvc.class)));
        context.refresh();
        new SpringBeanUtil().setApplicationContext(context);
        SaManager.setStpInterface(permissions);
        return context;
    }
}
