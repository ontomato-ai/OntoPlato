package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelRefusal;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.web.server.ResponseStatusException;

class UserPanelReadsTest {
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final UserSvc userSvc = mock(UserSvc.class);
    private final RoleSvc roleSvc = mock(RoleSvc.class);
    private final SysUserDao users = mock(SysUserDao.class);
    private final SysDomainMembershipDao memberships = mock(SysDomainMembershipDao.class);
    private final AuthorizationPolicies policies = mock(AuthorizationPolicies.class);
    private final UserGovernancePanelSvc owner = new UserGovernancePanelSvc(
            userSvc, roleSvc, null, policies, null, users, null, null, memberships, null);
    private final UserPanelReads panel = new UserPanelReads(owner, authorization);
    private final SubjectContext subject = administrator(true);

    private static SubjectContext administrator(boolean direct) {
        return caller(true, direct);
    }

    private static SubjectContext caller(boolean administrator, boolean direct) {
        return caller("admin", administrator, direct);
    }

    private static SubjectContext caller(String userId, boolean administrator, boolean direct) {
        var effectiveRoles = administrator ? Set.of("admin-role") : Set.<String>of();
        var roles = new RoleResolution(effectiveRoles, direct ? effectiveRoles : Set.of(),
                List.of(), Set.of(), Map.of(), administrator);
        return new SubjectContext(new VerifiedIdentity("d1", userId, CredentialLimit.UNRESTRICTED),
                roles, Map.of(), Set.of(), Set.of());
    }

    private static UserInfo member(String id, boolean builtInAdmin, boolean hasKey) {
        var user = new UserInfo();
        user.setId(id);
        user.setUserName("Alice " + id);
        user.setLoginCode("login-" + id);
        user.setIsAdmin(builtInAdmin ? 1 : 0);
        user.setHasApiKey(hasKey);
        return user;
    }

    @Test
    void queryKeepsThePublicOwnersPagingAndListFieldProjection() {
        allow("members.read");
        var user = member("u1", true, true);
        user.setLoginPasswd("stored-password");
        user.setPermissionAttributes(Map.of("costCenter", List.of("test")));
        when(userSvc.getUserInfoPage(2, 100, null, "d1")).thenReturn(new Page<>(2, 100, 101, List.of(user)));

        var parameters = Map.<String, Object>of("page", Map.of("number", 2, "size", 150), "domainId", "another-domain");
        JSONObject result;
        LocaleContextHolder.setLocale(Locale.SIMPLIFIED_CHINESE);
        try {
            result = (JSONObject) panel.memberQuery().handler().read(subject, parameters);
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
        var copy = GovernancePanelCopy.of("zh-CN");
        assertEquals(owner.query("d1", null, 2, 150, copy), result);
        assertEquals(101, result.getLongValue("total"));
        var row = result.getJSONArray("rows").getJSONObject(0);
        assertEquals("u1", row.getString("primaryKey"));
        assertFalse(row.getJSONObject("fields").containsKey("permissionAttributes"));
        assertFalse(row.getJSONObject("fields").containsKey("loginPasswd"));
        assertEquals(true, row.getJSONObject("fields").getBooleanValue("isBuiltInAccount"));
        verify(authorization, never()).decide(subject, new Management(UserController.Operations.API_KEYS_INSPECT));
    }

    @Test
    void memberQueryCarriesOnlyRequestedConclusionsBesideThePlainQuery() {
        allow("members.read");
        allow(UserController.Operations.API_KEYS_INSPECT);
        allow(UserController.Operations.API_KEY_REVOKE);
        when(userSvc.getUserInfoPage(1, 20, null, "d1"))
                .thenReturn(new Page<>(1, 20, 2, List.of(member("u1", true, true), member("u2", false, false))));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) panel.memberQuery().handler();

        var answer = (WorkbenchPanelRead.RowOperationsResult) handler.read(subject, Map.of(),
                List.of("users.remove", "users.revokeApiKey"));

        var payload = (JSONObject) answer.payload();
        assertEquals(2, payload.getLongValue("total"));
        assertEquals(List.of("u1", "u2"), payload.getJSONArray("rows").stream()
                .map(row -> ((JSONObject) row).getString("primaryKey")).toList());
        var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        var byUser = answer.rowOperations().get("platform:User");
        assertEquals(Set.of("users.remove", "users.revokeApiKey"), byUser.get("u1").keySet());
        assertFalse(byUser.get("u1").get("users.remove").available());
        assertEquals(copy.get("user.unavailable.builtinAdminRemove"),
                byUser.get("u1").get("users.remove").unavailable().reason());
        assertTrue(byUser.get("u1").get("users.revokeApiKey").available());
        assertTrue(byUser.get("u2").get("users.remove").available());
        assertFalse(byUser.get("u2").get("users.revokeApiKey").available());
        assertEquals(copy.get("user.unavailable.apiKeyMissing"),
                byUser.get("u2").get("users.revokeApiKey").unavailable().reason());
        verify(authorization).decide(subject, new Management(UserController.Operations.API_KEYS_INSPECT));
        verify(authorization).decide(subject, new Management(UserController.Operations.API_KEY_REVOKE));
    }

    @Test
    void memberQueryChecksApiKeyInspectOnlyForKeyOperationsOnANonEmptyPage() {
        allow("members.read");
        when(userSvc.getUserInfoPage(1, 20, null, "d1"))
                .thenReturn(new Page<>(1, 20, 1, List.of(member("u1", false, false))))
                .thenReturn(new Page<>(1, 20, 0, List.of()));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) panel.memberQuery().handler();

        var removeOnly = (WorkbenchPanelRead.RowOperationsResult) handler.read(subject, Map.of(), List.of("users.remove"));
        assertTrue(removeOnly.rowOperations().get("platform:User").get("u1").get("users.remove").available());
        var emptyPage = (JSONObject) handler.read(subject, Map.of(), List.of("users.revokeApiKey"));
        assertEquals(0, emptyPage.getJSONArray("rows").size());
        verify(authorization, never()).decide(subject, new Management(UserController.Operations.API_KEYS_INSPECT));
    }

    @Test
    void memberQueryMakesApiKeyInspectLossForbiddenBeforeConclusions() {
        allow("members.read");
        when(authorization.decide(subject, new Management(UserController.Operations.API_KEYS_INSPECT)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        when(userSvc.getUserInfoPage(1, 20, null, "d1"))
                .thenReturn(new Page<>(1, 20, 1, List.of(member("u1", false, false))));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) panel.memberQuery().handler();

        var refused = assertThrows(ResponseStatusException.class,
                () -> handler.read(subject, Map.of(), List.of("users.remove", "users.revokeApiKey")));
        assertEquals(403, refused.getStatusCode().value());
    }

    @Test
    void memberQueryRejectsAnUnsupportedRowOperation() {
        allow("members.read");
        var handler = (WorkbenchPanelRead.RowOperationsHandler) panel.memberQuery().handler();

        var refused = assertThrows(OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("users.unknown")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", refused.code());
        var batch = assertThrows(OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("users.issueApiKeyBatch")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", batch.code());
        verifyNoInteractions(userSvc);
    }

    @Test
    void memberOperationRefusalsKeepsUnauthorizedBeforeMissingMemberSemantics() {
        var unauthorized = caller("u-unauthorized", false, false);
        var authorized = caller("u-authorized", false, false);
        String forbidden = "You do not have permission for this management operation.";
        allow(unauthorized, UserController.Operations.API_KEYS_INSPECT);
        deny(unauthorized, UserController.Operations.API_KEY_REVOKE, forbidden);
        allow(authorized, UserController.Operations.API_KEYS_INSPECT);
        allow(authorized, UserController.Operations.API_KEY_REVOKE);
        when(memberships.queryList(any())).thenReturn(List.of());
        var parameters = Map.<String, Object>of("inspections", List.of(Map.of(
                "name", "revoke", "operation", "users.revokeApiKey", "ids", List.of("missing"))));

        var inspected = (JSONObject) panel.memberOperationRefusals().handler().read(unauthorized, parameters);
        assertEquals(List.of(forbidden), inspected.get("revoke"));
        verifyNoInteractions(memberships);
        var missing = assertThrows(GovernancePanelRefusal.class,
                () -> panel.memberOperationRefusals().handler().read(authorized, parameters));
        assertEquals("USER_NOT_FOUND", missing.code());
    }

    @Test
    void memberApiKeyAvailabilityFollowsManagementOperationGrantsForNonAdministrators() {
        var grantedNonAdmin = caller("u-api-key-operator", false, false);
        var membersOnlyNonAdmin = caller("u-members-only", false, false);
        String forbidden = "You do not have permission for this management operation.";
        allow(grantedNonAdmin, "members.read");
        allow(grantedNonAdmin, UserController.Operations.API_KEYS_INSPECT);
        allow(grantedNonAdmin, UserController.Operations.API_KEY_REVOKE);
        allow(grantedNonAdmin, UserController.Operations.API_KEYS_ISSUE_BATCH);

        allow(membersOnlyNonAdmin, "members.read");
        allow(membersOnlyNonAdmin, UserController.Operations.API_KEYS_INSPECT);
        deny(membersOnlyNonAdmin, UserController.Operations.API_KEY_REVOKE, forbidden);
        deny(membersOnlyNonAdmin, UserController.Operations.API_KEYS_ISSUE_BATCH, forbidden);

        when(userSvc.getUserInfoPage(1, 20, null, "d1"))
                .thenReturn(new Page<>(1, 20, 2, List.of(member("u1", false, true), member("u2", false, false))));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) panel.memberQuery().handler();
        var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());

        var grantedRows = (WorkbenchPanelRead.RowOperationsResult) handler.read(
                grantedNonAdmin, Map.of(), List.of("users.revokeApiKey"));
        assertTrue(grantedRows.rowOperations().get("platform:User").get("u1").get("users.revokeApiKey").available());
        assertFalse(grantedRows.rowOperations().get("platform:User").get("u2").get("users.revokeApiKey").available());
        assertEquals(copy.get("user.unavailable.apiKeyMissing"),
                grantedRows.rowOperations().get("platform:User").get("u2").get("users.revokeApiKey").unavailable().reason());

        var grantedBatch = (JSONObject) panel.memberOperationRefusals().handler().read(grantedNonAdmin,
                Map.of("inspections", List.of(Map.of("name", "issue", "operation", "users.issueApiKeyBatch"))));
        assertEquals(java.util.Collections.singletonList(null), grantedBatch.get("issue"));

        var deniedRows = (WorkbenchPanelRead.RowOperationsResult) handler.read(
                membersOnlyNonAdmin, Map.of(), List.of("users.revokeApiKey"));
        var deniedRowRevoke = deniedRows.rowOperations().get("platform:User").get("u1").get("users.revokeApiKey");
        assertFalse(deniedRowRevoke.available());
        assertEquals(forbidden, deniedRowRevoke.unavailable().reason());

        var deniedBatch = (JSONObject) panel.memberOperationRefusals().handler().read(membersOnlyNonAdmin,
                Map.of("inspections", List.of(Map.of("name", "issue", "operation", "users.issueApiKeyBatch"))));
        assertEquals(List.of(forbidden), deniedBatch.get("issue"));
        verifyNoInteractions(memberships);
    }

    @Test
    void effectiveManagementGroupsReadsTheSelectedMembersGrantsForAnOrganizationAdministrator() {
        var caller = administrator(false);
        allow(caller, "members.effective-permissions.read");
        var user = new SysUser();
        user.setId("u1");
        user.setActive(1);
        when(users.getById("u1")).thenReturn(user);
        when(memberships.queryList(any())).thenReturn(List.of(new SysDomainMembership()));
        var group = new ManagementOperations.Group(
                "members",
                List.of(ManagementOperations.Access.CHANGE),
                List.of(new ManagementOperations.Operation("members.remove", "Remove a member", ManagementOperations.Access.CHANGE)));
        when(policies.managementGroups()).thenReturn(List.of(group));
        when(policies.subjectPolicyGrants("d1", "u1")).thenReturn(new AuthorizationPolicies.SubjectPolicyGrants(
                List.of(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.ManagementGroupGrant(
                        "members", ManagementOperations.Access.CHANGE)),
                List.of()));

        var read = panel.memberEffectiveManagementGroups();
        assertEquals("platform:User", read.type());
        assertEquals("effectiveManagementGroups", read.name());
        var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        assertEquals(owner.effectiveManagementGroups("d1", "u1", copy),
                read.handler().read(caller, Map.of("primaryKey", "u1")));
    }

    @Test
    void ordinaryMemberReadDoesNotAdmitEffectivePermissionsOrAccountLookup() {
        allow("members.read");
        deny("members.effective-permissions.read");
        deny("members.accounts.lookup");
        var effective = assertThrows(ResponseStatusException.class,
                () -> panel.memberEffectivePermissions().handler().read(subject, Map.of("primaryKey", "u1")));
        assertEquals(403, effective.getStatusCode().value());
        var management = assertThrows(ResponseStatusException.class,
                () -> panel.memberEffectiveManagementGroups().handler().read(subject, Map.of("primaryKey", "u1")));
        assertEquals(403, management.getStatusCode().value());
        verifyNoInteractions(memberships, policies);
        var lookup = assertThrows(ResponseStatusException.class,
                () -> panel.memberLookupAccount().handler().read(subject, Map.of("keyword", "alice")));
        assertEquals(403, lookup.getStatusCode().value());
    }

    @Test
    void recordDoesNotReturnAnAccountThatIsNotAMemberAndKeepsTheOwnerRefusal() {
        allow("members.read");
        when(memberships.queryList(any())).thenReturn(List.of());
        var refused = assertThrows(GovernancePanelRefusal.class,
                () -> panel.memberRecord().handler().read(subject, Map.of("primaryKey", "other-user")));
        assertEquals("USER_NOT_FOUND", refused.code());
    }

    /** As in a deployed panel read, the subject carries no live data permission: the owner asks for the reader's own. */
    @Test
    void memberFormReadsDerivedValuesWithTheReadersOwnDataPermission() {
        allow("members.read");
        var permissions = mock(io.ontomato.dataengine.service.sys.UserPermissionSvc.class);
        var withPermissions = new UserPanelReads(new UserGovernancePanelSvc(
                userSvc, roleSvc, permissions, policies, null, users, mock(io.ontomato.dataengine.dao.sys.SysRoleDao.class),
                null, memberships, null), authorization);
        var user = new SysUser();
        user.setId("u1");
        user.setActive(1);
        when(users.getById("u1")).thenReturn(user);
        when(memberships.queryList(any())).thenReturn(List.of(new SysDomainMembership()));
        when(roleSvc.getUserRoles(Set.of("u1"), "d1")).thenReturn(Map.of());
        when(userSvc.getPermissionAttributes(Set.of("u1"), "d1")).thenReturn(Map.of());
        var source = new io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource(
                "empNo", "Employee", "wecom", "loginCode", "empNo", "exact");
        when(userSvc.getDerivedPermissionAttributes(org.mockito.ArgumentMatchers.eq("u1"), org.mockito.ArgumentMatchers.eq("d1"), any()))
                .thenAnswer(call -> List.of(new io.ontomato.dataengine.service.sys.bean.DerivedPermissionAttribute(source,
                        call.<java.util.function.Predicate<io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource>>getArgument(2)
                                .test(source) ? List.of("E001") : null)));
        var all = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
        all.setFullData(true);
        when(permissions.getDataPermission("admin", "d1")).thenReturn(all);

        var form = (JSONObject) withPermissions.memberForm().handler().read(subject, Map.of("primaryKey", "u1"));

        @SuppressWarnings("unchecked")
        var derived = (List<Map<String, Object>>) form.getJSONObject("values").get("derivedAttributes");
        assertEquals(List.of("E001"), derived.get(0).get("values"));
        verify(permissions).getDataPermission("admin", "d1");
    }

    private void allow(String operation) {
        allow(subject, operation);
    }

    private void allow(SubjectContext caller, String operation) {
        when(authorization.decide(caller, new Management(operation))).thenReturn(new Decision(true, null, null));
    }

    private void deny(String operation) {
        deny(subject, operation, "denied");
    }

    private void deny(SubjectContext caller, String operation, String reason) {
        when(authorization.decide(caller, new Management(operation)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", reason));
    }
}
