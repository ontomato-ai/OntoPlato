package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.identity.SaTokenIdentityService;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static io.ontomato.dataengine.test.ContractAssertions.*;
import java.lang.reflect.Proxy;
import java.util.*;
import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.context.SaTokenContextForThreadLocal;
import cn.dev33.satoken.context.model.*;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.filter.SaServletFilter;
import cn.dev33.satoken.jwt.StpLogicJwtForSimple;
import cn.dev33.satoken.spring.SaTokenContextRegister;
import cn.dev33.satoken.stp.StpUtil;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseConfiguration;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.controller.bean.LoginAuthVo;
import io.ontomato.dataengine.controller.sys.SSOController;
import io.ontomato.dataengine.controller.sys.UserController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.PraxisDomainProvisioner;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.authorization.PresetAgentRolePolicies;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.impl.DomainDataCleaner;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.sys.*;
import io.ontomato.dataengine.service.sys.bean.*;
import io.ontomato.dataengine.test.InMemoryDao;
import io.ontomato.dataengine.test.EmptyLockTables;
import io.ontomato.dataengine.test.PseudoTransactionManager;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SpringBeanUtil;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import io.ontomato.dataengine.util.SaTokenSession;

/** Real credential/services with isolated in-memory persistence; no LDAP, M3 or network. */
public class DomainIdentityContractTest {
    public static void main(String[] args) throws Exception {
        loginAndCredentialDomains();
        keyExchangeRevocationAndLogout();
        domainLocalManagement();
        builtInAdminCannotJoinAnotherDomain();
        new DomainIdentityContractTest().newDomainDefaultsAndGlobalDeletion();
        globalAccountSearchAndPasswordReset();
        System.out.println("DomainIdentityContractTest: 7 cross-boundary scenarios passed");
    }

    private static void loginAndCredentialDomains() throws Exception {
        Fixture f = new Fixture();
        f.request(null, "/sso/doLogin");
        var badCredentials = assertThrows(OwnerRefusal.class, () -> f.loginResponse("alice", "wrong", "A"));
        assertEquals("AUTH_INVALID_CREDENTIALS", badCredentials.code());
        assertFalse(StpUtil.isLogin());
        // An unavailable chosen domain returns the current choices instead of an error.
        var unavailable = f.loginResponse("alice", "pw", "C");
        assertTrue(unavailable.requiresDomainSelection());
        assertNull(unavailable.tk());
        assertEquals(Set.of("A", "B"), domainIds(unavailable.domains()));
        assertFalse(StpUtil.isLogin());
        var forbiddenDomain = assertThrows(OwnerRefusal.class, () -> f.loginResponse("superAdmin", "pw", "C"));
        assertEquals("AUTH_DOMAIN_NOT_AUTHORIZED", forbiddenDomain.code());
        assertFalse(StpUtil.isLogin());
        var choose = f.loginResponse("alice", "pw", null);
        assertTrue(choose.requiresDomainSelection());
        assertNull(choose.tk());
        assertNull(choose.user());
        assertFalse(new ObjectMapper().writeValueAsString(choose).contains("\"tk\""));
        assertFalse(StpUtil.isLogin());

        String a = f.login("alice", "A");
        String b = f.login("alice", "B");
        assertFalse(a.equals(b));
        assertEquals("A", StpUtil.stpLogic.getExtra(a, "domainId"));
        assertEquals("B", StpUtil.stpLogic.getExtra(b, "domainId"));
        assertEquals("A", SaTokenSession.getUserByToken(a).getDomainId());
        assertEquals("B", SaTokenSession.getUserByToken(b).getDomainId());
        f.login("superAdmin", null);
        f.domainSvc.update("A", "Renamed A", "");
        assertEquals("Renamed A", ((UserDetail) SaTokenSession.getUserByToken(a)).getDomainName());
        f.request(a, "/api/a");
        f.headers.put("domainId", "B");
        f.headers.put("uid", "superAdmin");
        assertTrue(StpUtil.hasRole("role-a"));
        assertFalse(StpUtil.hasRole("role-b"));
        // The SDK login type is independent of the user’s resolved domain.
        assertEquals(List.of("role-a"), f.permissions.getRoleList((Object) "alice", "login"));
        f.roleSvc.replaceRoleUserRlt("role-a", Set.of(), "A");
        assertFalse(StpUtil.hasRole("role-a"));
        f.userSvc.deleteByIds(Set.of("alice"), "A");
        assertNull(SaTokenSession.getUserByToken(a));
        assertEquals("B", SaTokenSession.getUserByToken(b).getDomainId());
        f.request(null, "/sso/doLogin");
        var removed = f.loginResponse("alice", "pw", "A");
        assertTrue(removed.requiresDomainSelection());
        assertNull(removed.tk());
        assertEquals(Set.of("B"), domainIds(removed.domains()));
        assertFalse(StpUtil.isLogin());
        f.userSvc.deleteByIds(Set.of("alice"), "B");
        assertEquals(List.of(), f.userSvc.getDomainsByLoginCode("alice"));
        assertNotNull(f.userDao.getById("alice"));
    }

    private static void keyExchangeRevocationAndLogout() throws Exception {
        Fixture f = new Fixture();
        assertFalse(aliceHasApiKey(f, "A"));
        String aKey = f.userSvc.createApiKey("alice", "A", "a").apiKey();
        assertTrue(aliceHasApiKey(f, "A"));
        assertFalse(aliceHasApiKey(f, "B"));
        String bKey = f.userSvc.createApiKey("alice", "B", "b").apiKey();
        String bLogin = f.login("alice", "B");
        f.sso.logout();
        assertNull(SaTokenSession.getUserByToken(bLogin));
        assertEquals("A", f.keyIdentity(aKey).getDomainId());
        assertEquals("B", f.keyIdentity(bKey).getDomainId());
        f.request(null, "/api/a");
        f.headers.put("X-API-Key", aKey);
        SaServletFilter filter = f.loginFilter("");
        filter.beforeAuth.run(null);
        assertFalse(StpUtil.isLogin());
        assertEquals("A", ApiKeyRequest.current().user().getDomainId());
        f.userSvc.revokeApiKeys("alice", "A");
        // The member list reports each domain's own Key: revoking A leaves B's Key listed.
        assertFalse(aliceHasApiKey(f, "A"));
        assertTrue(aliceHasApiKey(f, "B"));
        f.request(null, "/api/a");
        f.headers.put("X-API-Key", aKey);
        filter.beforeAuth.run(null);
        assertNull(ApiKeyRequest.current());
        assertEquals(401, f.ssoController.verifyByApiKey(new SSOController.TokenParam(null, null, aKey, null), null)
                .getStatusCode().value());
        assertNotNull(f.keyIdentity(bKey));
        String second = f.userSvc.createApiKey("alice", "B", "second").apiKey();
        assertNotNull(f.keyIdentity(bKey));
        assertNotNull(f.keyIdentity(second));
        f.userSvc.deleteByIds(Set.of("alice"), "B");
        assertNull(f.keyIdentity(second));
        // Rejoining starts without Keys: removal took them along instead of leaving them to revive.
        f.memberships.add("alice", "B", false);
        assertNull(f.keyIdentity(bKey));
        assertFalse(aliceHasApiKey(f, "B"));
    }

    private static void domainLocalManagement() throws Exception {
        Fixture f = new Fixture();
        f.orgMembers.records().addAll(List.of(
                SysOrgMembership.builder().id("oa").userId("alice").domainId("A").orgId("org-a").build(),
                SysOrgMembership.builder().id("ob").userId("alice").domainId("B").orgId("org-b").build()));
        f.attrs.records().addAll(List.of(
                SysUserPermissionAttr.builder().id("aa").userId("alice").domainId("A").attrName("code").attrValue("a").build(),
                SysUserPermissionAttr.builder().id("ab").userId("alice").domainId("B").attrName("code").attrValue("b").build()));
        f.login("admin-a", "A");
        UserInfo created = new UserInfo();
        created.setLoginCode("new-user"); created.setUserName("New"); created.setLoginPasswd(UserEncryptUtil.encrypt("pw"));
        created.setDomainId("B"); created.setIsAdmin(1); created.setRoles(List.of(f.roleDao.getById("role-a")));
        UserDetail saved = new UserController(f.userSvc, f.permissions, null, null).saveOrUpdate(null, null, created).getData();
        assertEquals("A", saved.getDomainId());
        assertEquals(0, saved.getIsAdmin());
        String originalPassword = f.userDao.getById(saved.getId()).getLoginPasswd();
        assertThrows(OwnerRefusal.class, () -> f.userSvc.addMember("only-b", Set.of("role-b"), "A"));
        assertNull(f.memberships.get("only-b", "A"));
        UserInfo rejected = f.userSvc.getUserInfoPage(1, 20, "New", "A").getData().getFirst();
        rejected.setUserName("Must not be written"); rejected.setRoles(List.of(f.roleDao.getById("role-b")));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.saveOrUpdate(rejected));
        assertEquals("New", f.userDao.getById(saved.getId()).getUserName());
        assertEquals(List.of("role-a"), f.roleSvc.getUserRoles(Set.of(saved.getId()), "A").get(saved.getId())
                .stream().map(SysRole::getId).toList());
        f.userSvc.addMember(saved.getId(), Set.of("role-b"), "B");
        assertEquals(originalPassword, f.userDao.getById(saved.getId()).getLoginPasswd());
        assertEquals(1, f.userSvc.getUserInfoPage(1, 20, "New", "B").getData().size());
        UserInfo edit = f.userSvc.getUserInfoPage(1, 20, "New", "A").getData().getFirst();
        edit.setUserName("Edited globally"); edit.setRoles(List.of()); edit.setIsAdmin(1);
        f.userSvc.saveOrUpdate(edit);
        assertEquals("Edited globally", f.userSvc.getUserDetailByUserId(saved.getId(), "B").getUserName());
        assertEquals(0, f.userSvc.getUserDetailByUserId(saved.getId(), "A").getIsAdmin());
        assertEquals(List.of("role-b"), f.roleSvc.getUserRoles(Set.of(saved.getId()), "B").get(saved.getId())
                .stream().map(SysRole::getId).toList());
        f.userSvc.resetUserPasswdByAdmin(saved.getId(), UserEncryptUtil.encrypt("changed"), "A");
        assertNotNull(f.userSvc.getUserByLoginCodeAndPassword("new-user", UserEncryptUtil.dbPasswdEnc("changed")));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.resetUserPasswdByAdmin("only-b", UserEncryptUtil.encrypt("x"), "A"));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.deleteByIds(Set.of("admin-a"), "A"));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.deleteGlobalByIds(Set.of("alice")));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.searchGlobalAccounts("alice", 1, 20));
        f.userSvc.deleteByIds(Set.of("alice"), "A");
        assertEquals(List.of("ob"), f.orgMembers.records().stream().map(SysOrgMembership::getId).toList());
        assertEquals(Map.of("code", List.of("b")), f.userSvc.getPermissionAttributes(Set.of("alice"), "B").get("alice"));
        assertEquals(Set.of("role-b"), f.roleSvc.getUserRoles(Set.of("alice"), "B").get("alice").stream()
                .map(SysRole::getId).collect(java.util.stream.Collectors.toSet()));
    }

    private static void builtInAdminCannotJoinAnotherDomain() throws Exception {
        Fixture f = new Fixture();
        f.userDao.insert(account("admin-b")); f.memberships.add("admin-b", "B", true);
        UserController controller = new UserController(f.userSvc, f.permissions, null, null);
        String aToken = f.login("admin-a", "A");
        String aPassword = f.userDao.getById("admin-a").getLoginPasswd();
        f.login("admin-b", "B");
        assertEquals("admin-a", controller.findAccount(Map.of("loginCode", "admin-a")).getData().id());
        assertThrows(OwnerRefusal.class, () -> controller.addMember(
                new UserController.AddMember("admin-a", Set.of("role-b"))));
        assertThrows(OwnerRefusal.class, () -> f.memberships.add("admin-a", "B", true));
        assertNull(f.memberships.get("admin-a", "B"));
        assertEquals(Map.of(), f.roleSvc.getUserRoles(Set.of("admin-a"), "B"));
        UserInfo edit = SystemUtils.copy(f.userDao.getById("admin-a"), UserInfo.class);
        edit.setUserName("Cross-domain change"); edit.setDomainId("A");
        edit.setRoles(List.of(f.roleDao.getById("role-b")));
        assertThrows(OwnerRefusal.class, () -> controller.saveOrUpdate(null, null, edit));
        assertThrows(OwnerRefusal.class, () -> controller.resetUserPasswdByAdmin(null, null,
                new UserController.ResetPwd("admin-a", UserEncryptUtil.encrypt("forbidden"))));
        assertEquals("admin-a", f.userDao.getById("admin-a").getUserName());
        assertEquals(aPassword, f.userDao.getById("admin-a").getLoginPasswd());
        assertEquals("A", SaTokenSession.getUserByToken(aToken).getDomainId());
        assertEquals(1, ((UserDetail) SaTokenSession.getUserByToken(aToken)).getIsAdmin());
        assertThrows(OwnerRefusal.class, () -> controller.addMember(
                new UserController.AddMember("superAdmin", Set.of("role-b"))));
        assertNull(f.memberships.get("superAdmin", "B"));

        // The same built-in administrator retains its existing in-domain maintenance APIs.
        f.request(aToken, "/user/saveOrUpdate");
        edit.setUserName("Updated in A"); edit.setRoles(List.of(f.roleDao.getById("role-a")));
        assertEquals("Updated in A", controller.saveOrUpdate(null, null, edit).getData().getUserName());
        controller.resetUserPasswdByAdmin(null, null,
                new UserController.ResetPwd("admin-a", UserEncryptUtil.encrypt("changed-in-a")));
        assertNotNull(f.userSvc.getUserByLoginCodeAndPassword("admin-a", UserEncryptUtil.dbPasswdEnc("changed-in-a")));
        assertEquals(1, f.memberships.add("admin-a", "A", true).getIsAdmin());

        // Ordinary role names never create built-in identity or block cross-domain sharing.
        f.roleDao.getById("role-a").setRoleName("admin");
        f.roleDao.getById("role-b").setRoleName("superAdmin");
        f.roleSvc.addUserRolesRlt("only-b", Set.of("role-b"), "B");
        UserDetail shared = controller.addMember(new UserController.AddMember("only-b", Set.of("role-a"))).getData();
        assertEquals(0, shared.getIsAdmin());
        assertEquals(List.of("admin"), f.roleSvc.getUserRoles(Set.of("only-b"), "A").get("only-b")
                .stream().map(SysRole::getRoleName).toList());
        assertEquals(List.of("superAdmin"), f.roleSvc.getUserRoles(Set.of("only-b"), "B").get("only-b")
                .stream().map(SysRole::getRoleName).toList());
        assertEquals(0, f.memberships.get("only-b", "B").getIsAdmin());
    }

    @Test
    void deletingRoleRemovesItsPolicyLinks() throws Exception {
        Fixture f = new Fixture();
        f.roleSvc.replaceRoleUserRlt("role-a", Set.of(), "A");
        assertEquals(List.of("A", "B"), f.rolePosts.records().stream().map(SysRolePostRlt::getId).toList());

        f.roleSvc.deleteById("role-a", "A");

        assertNull(f.roleDao.getById("role-a"));
        assertEquals(List.of("role-b"), f.rolePosts.records().stream().map(SysRolePostRlt::getRoleId).toList());
    }

    @Test
    void newDomainDefaultsAndGlobalDeletion() throws Exception {
        Fixture f = new Fixture();
        f.roleDao.getById("role-a").setRoleName("superAdmin");
        f.login("alice", "A");
        assertTrue(StpUtil.hasRole("superAdmin"));
        assertEquals(0, ((UserDetail) SystemUtils.getCurUser()).getIsAdmin());
        assertThrows(OwnerRefusal.class, () -> f.userSvc.deleteGlobalByIds(Set.of("only-b")));
        assertThrows(ServiceException.class,
                () -> f.domainSvc.create("Denied", "", "denied", UserEncryptUtil.encrypt("denied-pw")));
        assertThrows(ServiceException.class, () -> f.domainSvc.update("A", "Denied", ""));
        f.login("superAdmin", null);
        assertNull(SystemUtils.getCurUser().getDomainId());
        assertThrows(ServiceException.class, () -> f.domainSvc.create("NoPass", "", "nopass-admin", null));
        assertThrows(ServiceException.class, () -> f.domainSvc.create("BlankPass", "", "blank-admin", ""));
        assertThrows(ServiceException.class,
                () -> f.domainSvc.create("SpacesPass", "", "spaces-admin", UserEncryptUtil.encrypt("   ")));
        org.mockito.Mockito.verifyNoInteractions(f.presetAgentInitializer, f.presetRoles, f.authorizationStore);
        org.mockito.Mockito.when(f.authorizationStore.domainPolicy(org.mockito.ArgumentMatchers.anyString()))
                .thenAnswer(call -> f.memberPolicy(call.getArgument(0)));
        SysDomain created = f.domainSvc.create("Created", "", "created-admin", UserEncryptUtil.encrypt("created-admin-pw"));
        assertNotNull(f.userSvc.getUserByLoginCodeAndPassword("created-admin", UserEncryptUtil.dbPasswdEnc("created-admin-pw")));
        assertNull(f.userSvc.getUserByLoginCodeAndPassword("created-admin", UserEncryptUtil.dbPasswdEnc("admin")));
        var memberPolicy = f.memberPolicy(created.getId());
        var retriever = new ObjectTarget(created.getId(), Kind.AGENT, OntologyAgentStore.RETRIEVER);
        org.mockito.Mockito.verify(f.authorizationStore).grantObject(new ObjectGrant(memberPolicy.policyId(), retriever, Verb.USE, null));
        List<SysRole> userRoles = f.roleSvc.getRolesByName(Set.of("user"), created.getId());
        List<SysRole> adminRoles = f.roleSvc.getRolesByName(Set.of("admin"), created.getId());
        assertEquals(1, userRoles.size());
        assertEquals(1, adminRoles.size());
        var initOrder = org.mockito.Mockito.inOrder(f.entryPolicies, f.presetRoles);
        initOrder.verify(f.entryPolicies).initializeDomain(created.getId(), userRoles.getFirst().getId(), adminRoles.getFirst().getId());
        initOrder.verify(f.presetRoles).initialize(created.getId(), List.of(retriever.id()));
        org.mockito.Mockito.verify(f.presetAgentInitializer).initializeDomain(created.getId());
        org.mockito.Mockito.verify(f.praxisProvisioner)
                .provisionAsync(created.getId());
        List<SysRole> roles = userRoles;
        assertEquals(1, roles.size());
        assertNull(f.userSvc.findAccount("user"));
        f.userSvc.addMember("alice", Set.of(roles.getFirst().getId()), created.getId());
        var permission = f.permissions.getDataPermission("alice", created.getId());
        assertTrue(permission.isFullData());
        assertNull(permission.getRowPermissionMQLByClassName("/new/class"));
        assertEquals(1L, f.posts.records().stream().filter(p -> created.getId().equals(p.getDomainId())
                && Integer.valueOf(1).equals(p.getFullData())).count());
        assertFalse(f.permissions.getDataPermission("alice", "A").isFullData());
        JSONObject graph = FunctionPackage.toSourceAnalysis(
                JSONArray.of(JSONObject.of(
                        "key", "salary",
                        "transform", "Direct salary",
                        "sources", JSONArray.of(JSONObject.of(
                                "className", "/new/class",
                                "attrName", "salary",
                                "use", "detail")))),
                null,
                List.of(Map.of("className", "/new/class", "attrs", List.of(Map.of("name", "salary")))));
        JSONArray visible = QueryPermissions.mask(
                JSONArray.of(JSONObject.of("salary", 123)), graph, permission);
        assertEquals(123, visible.getJSONObject(0).getIntValue("salary"));
        String aToken = f.login("alice", "A");
        String bToken = f.login("alice", "B");
        f.login("superAdmin", null);
        f.domainSvc.update("A", "Updated A", "");
        assertEquals("Updated A", ((UserDetail) SaTokenSession.getUserByToken(aToken)).getDomainName());
        f.userSvc.resetUserPasswdByAdmin("superAdmin", UserEncryptUtil.encrypt("new-password"), null);
        assertThrows(OwnerRefusal.class, () -> f.userSvc.deleteGlobalByIds(Set.of("superAdmin")));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.deleteGlobalByIds(Set.of("admin-a")));
        f.domainSvc.delete("A");
        assertNotNull(f.userDao.getById("alice")); assertNotNull(f.userDao.getById("admin-a"));
        assertNull(SaTokenSession.getUserByToken(aToken));
        assertEquals("B", SaTokenSession.getUserByToken(bToken).getDomainId());
        assertEquals(List.of("alice"), f.userSvc.searchGlobalAccounts("alice", 1, 20).getData().stream()
                .map(UserSvc.GlobalAccount::id).toList());
        f.userSvc.deleteGlobalByIds(Set.of("alice"));
        assertNull(f.userDao.getById("alice")); assertNull(SaTokenSession.getUserByToken(bToken));
        assertEquals(List.of(), f.userSvc.getDomainsByLoginCode("alice"));
    }

    private static void globalAccountSearchAndPasswordReset() throws Exception {
        Fixture f = new Fixture();
        SysUser byLogin = account("zhang-li"); byLogin.setUserName("Li");
        SysUser byName = account("wang"); byName.setUserName("zhang wang");
        SysUser deleted = account("zhang-gone"); deleted.setActive(0);
        f.userDao.insert(byLogin); f.userDao.insert(byName); f.userDao.insert(deleted);
        f.userDao.getById("superAdmin").setUserName("zhang platform");
        f.memberships.add("zhang-li", "A", false);

        // Only the domainless superAdmin may list global accounts.
        f.login("admin-a", "A");
        assertThrows(OwnerRefusal.class, () -> f.userSvc.searchGlobalAccounts("", 1, 20));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.resetUserPasswdByAdmin("only-b", UserEncryptUtil.encrypt("x"), "A"));

        f.login("superAdmin", null);
        // The keyword matches loginCode or userName; superAdmin and deleted accounts never appear.
        var matched = f.userSvc.searchGlobalAccounts("zhang", 1, 20);
        assertEquals(2L, matched.getTotalRows());
        assertEquals(Map.of("zhang-li", Set.of("A"), "wang", Set.of()), matched.getData().stream().collect(
                java.util.stream.Collectors.toMap(UserSvc.GlobalAccount::id, a -> domainIds(a.domains()))));
        // An empty keyword pages through every ordinary account, each with all of its domains.
        var all = f.userSvc.searchGlobalAccounts("", 1, 20);
        assertEquals(Set.of("alice", "admin-a", "only-b", "zhang-li", "wang"),
                all.getData().stream().map(UserSvc.GlobalAccount::id).collect(java.util.stream.Collectors.toSet()));
        assertEquals(Set.of("A", "B"), all.getData().stream().filter(a -> a.id().equals("alice")).findFirst()
                .map(a -> domainIds(a.domains())).orElseThrow());
        var firstPage = f.userSvc.searchGlobalAccounts("", 1, 2);
        assertEquals(5L, firstPage.getTotalRows());
        assertEquals(2, firstPage.getData().size());
        assertEquals(0, f.userSvc.searchGlobalAccounts("nobody", 1, 20).getData().size());

        // superAdmin resets the password of a domain's only admin; missing or deleted targets are rejected.
        f.userSvc.resetUserPasswdByAdmin("admin-a", UserEncryptUtil.encrypt("reset-by-platform"), null);
        assertNotNull(f.userSvc.getUserByLoginCodeAndPassword("admin-a", UserEncryptUtil.dbPasswdEnc("reset-by-platform")));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.resetUserPasswdByAdmin("ghost", UserEncryptUtil.encrypt("x"), null));
        assertThrows(OwnerRefusal.class, () -> f.userSvc.resetUserPasswdByAdmin("zhang-gone", UserEncryptUtil.encrypt("x"), null));
    }

    static Set<String> domainIds(List<DomainMembershipSvc.DomainOption> domains) {
        return domains.stream().map(DomainMembershipSvc.DomainOption::id).collect(java.util.stream.Collectors.toSet());
    }
    static boolean aliceHasApiKey(Fixture f, String domainId) {
        return f.userSvc.getUserInfoPage(1, 20, "alice", domainId).getData().getFirst().isHasApiKey();
    }
    static SysUser account(String id) {
        io.ontomato.dataengine.core.utils.AuthCryptoTestSupport.ensureInstalled();
        SysUser user = new SysUser(); user.setId(id); user.setLoginCode(id); user.setUserName(id);
        user.setLoginPasswd(UserEncryptUtil.dbPasswdEnc("pw")); user.setActive(1); user.setEnable(1);
        return user;
    }
    static LoginAuthVo auth(String login, String password, String domain) {
        io.ontomato.dataengine.core.utils.AuthCryptoTestSupport.ensureInstalled();
        LoginAuthVo auth = new LoginAuthVo(); auth.setLoginCode(UserEncryptUtil.encrypt(login));
        auth.setPassword(UserEncryptUtil.encrypt(password)); auth.setDomainId(domain); return auth;
    }
    interface Invocation { Object apply(String method, Object[] args) throws Exception; }
    @SuppressWarnings("unchecked")
    static <T> T stub(Class<T> type, Invocation handler) {
        return (T) Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type},
                (proxy, method, args) -> handler.apply(method.getName(), args));
    }
    static void field(Object target, String name, Object value) throws Exception {
        var field = target.getClass().getDeclaredField(name); field.setAccessible(true); field.set(target, value);
    }

    public static final class Fixture {
        final InMemoryDao<SysUser> users = new InMemoryDao<>(List.of(account("alice"), account("admin-a"), account("only-b"), account("superAdmin")));
        public final SysUserDao userDao = users.proxy(SysUserDao.class);
        final InMemoryDao<SysDomain> domains = new InMemoryDao<>(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", "")));
        final InMemoryDao<SysDomainMembership> members = new InMemoryDao<>(List.of());
        final SysDomainMembershipDao memberDao = members.proxy(SysDomainMembershipDao.class);
        final InMemoryDao<SysApiKey> apiKeys = new InMemoryDao<>(List.of());
        final DomainMembershipSvc memberships = new DomainMembershipSvc(memberDao, domains.proxy(SysDomainDao.class), userDao);
        final InMemoryDao<SysRole> roles = new InMemoryDao<>(List.of());
        final SysRoleDao roleDao = roles.proxy(SysRoleDao.class);
        final InMemoryDao<SysRoleUserRlt> roleUsers = new InMemoryDao<>(List.of());
        final InMemoryDao<SysRolePostRlt> rolePosts = new InMemoryDao<>(List.of());
        final InMemoryDao<SysPost> posts = new InMemoryDao<>(List.of());
        final InMemoryDao<SysDataPermission> data = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgUnit> units = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgMembership> orgMembers = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgPosition> positions = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgPositionAssignment> assignments = new InMemoryDao<>(List.of());
        final InMemoryDao<SysUserPermissionAttr> attrs = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgRoleGrant> orgGrants = new InMemoryDao<>(List.of());
        final InMemoryDao<SysOrgGrantScope> scopes = new InMemoryDao<>(List.of());
        final OrganizationSvcImpl organization;
        final RoleSvcImpl roleSvc;
        public final UserSvcImpl userSvc;
        final UserPermissionSvcImpl permissions;
        final JdbcAuthorizationStore authorizationStore = org.mockito.Mockito.mock(JdbcAuthorizationStore.class);
        final PresetAgentRolePolicies presetRoles = org.mockito.Mockito.mock(PresetAgentRolePolicies.class);
        final PresetAgentInitializer presetAgentInitializer = org.mockito.Mockito.mock(PresetAgentInitializer.class);
        final PraxisDomainProvisioner praxisProvisioner = org.mockito.Mockito.mock(PraxisDomainProvisioner.class);
        final io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies entryPolicies =
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies.class);
        public final DomainSvcImpl domainSvc;
        final SSOProps props = new SSOProps();
        final SSOSvcImpl sso;
        final SSOController ssoController;
        final Map<String, String> headers = new HashMap<>();
        HttpServletRequest servlet;

        public Fixture() throws Exception {
            io.ontomato.dataengine.core.utils.AuthCryptoTestSupport.ensureInstalled();
            var noDerived = io.ontomato.dataengine.test.NoDerivedAttributes.sources();
            organization = new OrganizationSvcImpl(units.proxy(SysOrgUnitDao.class), orgMembers.proxy(SysOrgMembershipDao.class),
                    positions.proxy(SysOrgPositionDao.class), assignments.proxy(SysOrgPositionAssignmentDao.class), orgGrants.proxy(SysOrgRoleGrantDao.class),
                    attrs.proxy(SysUserPermissionAttrDao.class), scopes.proxy(SysOrgGrantScopeDao.class), userDao, roleDao, memberships,
                    new TransactionTemplate(new PseudoTransactionManager()), EmptyLockTables.jdbcTemplate());
            roleSvc = new RoleSvcImpl(userDao, roleDao, roleUsers.proxy(SysRoleUserRltDao.class), rolePosts.proxy(SysRolePostRltDao.class),
                    posts.proxy(SysPostDao.class), orgGrants.proxy(SysOrgRoleGrantDao.class), memberships, memberDao);
            userSvc = new UserSvcImpl(userDao, roleSvc, attrs.proxy(SysUserPermissionAttrDao.class), organization, memberships, memberDao,
                    apiKeys.proxy(SysApiKeyDao.class),
                    new TransactionTemplate(new PseudoTransactionManager()), EmptyLockTables.jdbcTemplate(), org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), noDerived);
            AdminService admin = stub(AdminService.class, (name, args) -> Map.of("classDef", List.of()));
            permissions = new UserPermissionSvcImpl(roleUsers.proxy(SysRoleUserRltDao.class), rolePosts.proxy(SysRolePostRltDao.class),
                    data.proxy(SysDataPermissionDao.class),
                    userDao, roleDao, posts.proxy(SysPostDao.class), organization,
                    new ParameterizedRowPermissionSvc(admin, userDao, memberships, organization,
                            new MemberSubjectAttributeLookup(userDao, userSvc, organization, noDerived)), memberships);
            for (String domain : List.of("A", "B")) {
                SysRole role = new SysRole(); role.setId("role-" + domain.toLowerCase()); role.setRoleName(role.getId());
                role.setDomainId(domain); role.setRoleType(0); roleDao.insert(role);
                SysPost post = new SysPost(); post.setId("post-" + domain); post.setDomainId(domain); post.setPostType(1); posts.records().add(post);
                rolePosts.records().add(SysRolePostRlt.builder().id(domain).roleId(role.getId()).postId(post.getId()).postType(1).build());
                memberships.add("alice", domain, false); roleSvc.addUserRolesRlt("alice", Set.of(role.getId()), domain);
            }
            memberships.add("admin-a", "A", true); memberships.add("only-b", "B", false);
            sso = new SSOSvcImpl(userSvc, permissions, props);
            ssoController = new SSOController(props, sso, userSvc, permissions);
            DomainDataCleaner inMemoryCleaner = new DomainDataCleaner() {
                @Override
                public SysDomain sealDomain(String domainId) {
                    SysDomain domain = domains.proxy(SysDomainDao.class).getById(domainId);
                    if (domain == null) return null;
                    memberDao.deleteByCdt(CSysDomainMembership.builder().domainIdEqual(domainId).build());
                    return domain;
                }

                @Override
                public void deleteDomainAtomically(String domainId, String domainName, String actorId, String actorLoginCode) {
                    Set<String> roleIds = roles.records().stream()
                            .filter(r -> domainId.equals(r.getDomainId())).map(SysRole::getId).collect(java.util.stream.Collectors.toSet());
                    Set<String> postIds = posts.records().stream()
                            .filter(p -> domainId.equals(p.getDomainId())).map(SysPost::getId).collect(java.util.stream.Collectors.toSet());
                    data.records().removeIf(d -> postIds.contains(d.getPostId()));
                    rolePosts.records().removeIf(rp -> roleIds.contains(rp.getRoleId()));
                    roleUsers.records().removeIf(ru -> roleIds.contains(ru.getRoleId()));
                    posts.records().removeIf(p -> domainId.equals(p.getDomainId()));
                    roles.records().removeIf(r -> domainId.equals(r.getDomainId()));
                    orgGrants.records().removeIf(g -> domainId.equals(g.getDomainId()));
                    assignments.records().removeIf(a -> domainId.equals(a.getDomainId()));
                    orgMembers.records().removeIf(m -> domainId.equals(m.getDomainId()));
                    positions.records().removeIf(p -> domainId.equals(p.getDomainId()));
                    units.records().removeIf(u -> domainId.equals(u.getDomainId()));
                    attrs.records().removeIf(a -> domainId.equals(a.getDomainId()));
                    scopes.records().removeIf(s -> domainId.equals(s.getDomainId()));
                    memberDao.deleteByCdt(CSysDomainMembership.builder().domainIdEqual(domainId).build());
                    domains.proxy(SysDomainDao.class).deleteById(domainId);
                }
            };
            var postSvc = new io.ontomato.dataengine.service.sys.impl.PostSvcImpl(
                    posts.proxy(SysPostDao.class), null, rolePosts.proxy(SysRolePostRltDao.class), null);
            domainSvc = new DomainSvcImpl(domains.proxy(SysDomainDao.class), userDao, roleDao, postSvc,
                    rolePosts.proxy(SysRolePostRltDao.class), roleUsers.proxy(SysRoleUserRltDao.class),
                    inMemoryCleaner, memberships, memberDao, presetAgentInitializer,
                    new PresetAgentPolicies(authorizationStore, presetRoles),
                    entryPolicies);
            field(domainSvc, "adminService", admin);
            field(domainSvc, "episteme", org.mockito.Mockito.mock(
                    io.ontomato.dataengine.episteme.EpistemeStartupReconciler.class));
            field(domainSvc, "transactions", new TransactionTemplate(new PseudoTransactionManager()));
            field(domainSvc, "businessConfigService", stub(BusinessConfigService.class, (name, args) -> null));
            field(domainSvc, "praxisDomainProvisioner", praxisProvisioner);
            GenericApplicationContext context = new GenericApplicationContext();
            context.getBeanFactory().registerSingleton("userSvc", userSvc);
            context.getBeanFactory().registerSingleton("permissions", permissions);
            context.getBeanFactory().registerSingleton("identityService", new SaTokenIdentityService(permissions, memberships));
            context.refresh(); new SpringBeanUtil().setApplicationContext(context);
            SaManager.setConfig(new SaTokenConfig().setTokenName("tk").setIsReadCookie(false).setIsWriteHeader(false)
                    .setDataRefreshPeriod(-1).setIsPrint(false).setJwtSecretKey("isolated-domain-contract-test-secret-only"));
            SaManager.setSaTokenDao(new SaTokenDaoDefaultImpl());
            SaManager.setSaTokenContext(new SaTokenContextForThreadLocal());
            StpUtil.setStpLogic(new StpLogicJwtForSimple()); SaManager.setStpInterface(permissions);
            request(null, "/");
        }
        PolicyRef memberPolicy(String domainId) {
            var role = roles.records().stream()
                    .filter(r -> domainId.equals(r.getDomainId()) && DomainMemberPolicy.isReservedRole(r))
                    .findFirst().orElseThrow();
            var policy = rolePosts.records().stream()
                    .filter(link -> role.getId().equals(link.getRoleId()))
                    .map(SysRolePostRlt::getPostId)
                    .findFirst().orElseThrow();
            return new PolicyRef(role.getId(), policy, PolicyKind.OBJECT);
        }
        <T> T empty(Class<T> type) { return new InMemoryDao<>(List.of()).proxy(type); }
        User keyIdentity(String key) { return userSvc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(key)); }
        SSOController.LoginResult loginResponse(String user, String password, String domain) {
            return ssoController.doLogin(auth(user, password, domain), servlet).getData();
        }
        public String login(String user, String domain) {
            request(null, "/sso/doLogin"); return loginResponse(user, "pw", domain).tk();
        }
        /** The edition login filter as BaseConfiguration builds it. */
        public SaServletFilter loginFilter(String serviceToken) throws Exception {
            return loginFilter(serviceToken, "");
        }

        public SaServletFilter loginFilter(String serviceToken, String praxisToken) throws Exception {
            BaseConfiguration config = new BaseConfiguration();
            config.setSSOProps(props);
            var method = BaseConfiguration.class.getDeclaredMethod("getSaServletFilter", SSOProps.class, UserSvc.class,
                    WorkbenchServiceAuthentication.class, io.ontomato.dataengine.service.PraxisServiceAuthentication.class,
                    SaTokenContextRegister.class);
            method.setAccessible(true);
            return (SaServletFilter) method.invoke(config, props, userSvc,
                    new WorkbenchServiceAuthentication(serviceToken),
                    new io.ontomato.dataengine.service.PraxisServiceAuthentication(praxisToken),
                    new SaTokenContextRegister());
        }
        public void request(String token, String path) {
            headers.clear(); if (token != null) headers.put("tk", token);
            Map<String, Object> storage = new HashMap<>();
            Map<String, Object> attributes = new HashMap<>();
            HttpSession session = stub(HttpSession.class, (method, args) -> method.equals("getAttribute") ? attributes.get(args[0]) : null);
            servlet = stub(HttpServletRequest.class, (method, args) -> switch (method) {
                case "getSession" -> session;
                case "getDispatcherType" -> DispatcherType.REQUEST;
                case "getHeader" -> headers.get(args[0]);
                case "getRequestURI", "getServletPath" -> path;
                case "getAttribute" -> attributes.get(args[0]);
                case "setAttribute" -> { attributes.put((String) args[0], args[1]); yield null; }
                case "removeAttribute" -> attributes.remove(args[0]);
                default -> null;
            });
            SaRequest request = stub(SaRequest.class, (method, args) -> switch (method) {
                case "getHeader" -> headers.get(args[0]);
                case "getSource" -> servlet;
                case "getRequestPath", "getUrl" -> path;
                case "getMethod" -> "POST";
                case "isAjax" -> true;
                case "getParamNames" -> List.of();
                case "getParamMap" -> Map.of();
                default -> null;
            });
            SaStorage saStorage = new SaStorage() {
                public Object getSource() { return storage; }
                public Object get(String key) { return storage.get(key); }
                public SaStorage set(String key, Object value) { storage.put(key, value); return this; }
                public SaStorage delete(String key) { storage.remove(key); return this; }
            };
            SaManager.getSaTokenContext().setContext(request, stub(SaResponse.class, (method, args) -> null), saStorage);
            RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(servlet));
        }
    }
}
