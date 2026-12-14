package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.service.sys.impl.RoleSvcImpl;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

class DomainMemberDisplayNameTest {

    @Test
    void reservedRoleAndPolicyDisplayLocalizedNameAndDescriptionAcrossListsRecordsFormsAndGraphs() {
        String domainId = "d1";
        var jdbc = createSchema(domainId);
        var domainMemberPolicy = new DomainMemberPolicy(jdbc);
        var store = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);

        SysPostInfo reservedPolicy = new SysPostInfo();
        reservedPolicy.setId("p-default");
        reservedPolicy.setDomainId(domainId);
        reservedPolicy.setPostName("域成员默认对象策略");
        reservedPolicy.setPostType(PolicyTypes.OBJECT);

        SysPostInfo reservedMgmtPolicy = new SysPostInfo();
        reservedMgmtPolicy.setId("p-default-mgmt");
        reservedMgmtPolicy.setDomainId(domainId);
        reservedMgmtPolicy.setPostName(DomainMemberPolicy.MANAGEMENT_POLICY_NAME);
        reservedMgmtPolicy.setPostType(PolicyTypes.MANAGEMENT);

        SysPostInfo regularPolicy = new SysPostInfo();
        regularPolicy.setId("p-editors");
        regularPolicy.setDomainId(domainId);
        regularPolicy.setPostName("Editors");
        regularPolicy.setPostType(PolicyTypes.OBJECT);

        PostSvc postSvc = mock(PostSvc.class);
        Page<SysPostInfo> postPage = new Page<>();
        postPage.setData(List.of(reservedPolicy, reservedMgmtPolicy, regularPolicy));
        postPage.setTotalRows(3);
        when(postSvc.getPostPage(1, 20, null, domainId)).thenReturn(postPage);
        SysRolePostRltDao rolePostDao = mock(SysRolePostRltDao.class);
        when(rolePostDao.queryList(any())).thenReturn(List.of());
        SysRoleUserRltDao roleUserDao = mock(SysRoleUserRltDao.class);
        when(roleUserDao.queryList(any())).thenReturn(List.of());
        SysDataPermissionDao dataPermissionDao = mock(SysDataPermissionDao.class);
        when(dataPermissionDao.queryList(any())).thenReturn(List.of());
        SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
        when(membershipDao.queryList(any())).thenReturn(List.of());

        var policyPanel = new PermissionPolicyGovernancePanelSvc(
                postSvc, mock(PermissionPolicyDataForm.class), mock(PermissionPolicyObjectForm.class),
                mock(AuthorizationService.class), mock(AuthorizationPolicies.class), store, domainMemberPolicy,
                mock(SysPostDao.class), mock(SysRoleDao.class), rolePostDao,
                dataPermissionDao, mock(WorkflowStepGrantDao.class), mock(ActionDao.class),
                mock(MemberPermissionPolicyDirectory.class), mock(ObjectPermissionService.class));

        SysRole reservedRole = new SysRole();
        reservedRole.setId("r-member");
        reservedRole.setDomainId(domainId);
        reservedRole.setRoleName(DomainMemberPolicy.ROLE_NAME);
        reservedRole.setRoleType(DomainMemberPolicy.ROLE_TYPE);
        reservedRole.setRoleDesc("域成员");

        SysRole regularRole = new SysRole();
        regularRole.setId("r-analyst");
        regularRole.setDomainId(domainId);
        regularRole.setRoleName("Analyst");
        regularRole.setRoleType(0);
        regularRole.setRoleDesc("Business analyst role");

        RoleSvc roleSvc = mock(RoleSvc.class);
        Page<SysRole> rolePage = new Page<>();
        rolePage.setData(List.of(reservedRole, regularRole));
        rolePage.setTotalRows(2);
        when(roleSvc.getRolePage(1, 20, null, domainId)).thenReturn(rolePage);
        when(roleSvc.getRoleUsers(any(), eq(domainId))).thenReturn(List.of());
        when(roleSvc.getRolePosts(any(), eq(domainId))).thenReturn(List.of());
        SysRoleDao roleDao = mock(SysRoleDao.class);
        when(roleDao.getById("r-member")).thenReturn(reservedRole);
        when(roleDao.getByIds(Set.of("r-member", "r-analyst"))).thenReturn(List.of(reservedRole, regularRole));
        SysOrgRoleGrantDao orgGrantDao = mock(SysOrgRoleGrantDao.class);
        when(orgGrantDao.queryList(any())).thenReturn(List.of());
        SysPostDao postDao = mock(SysPostDao.class);
        when(postDao.queryList(any())).thenReturn(List.of());

        var rolePanel = new RoleGovernancePanelSvc(
                roleSvc, roleDao, roleUserDao, rolePostDao, orgGrantDao,
                membershipDao, mock(SysUserDao.class), postDao, mock(TransactionTemplate.class),
                mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class), mock(WorkflowStepGrantDao.class), mock(WorkflowDao.class),
                store, dataPermissionDao, mock(PermissionPolicyObjectForm.class), mock(AdminService.class),
                mock(ObjectPermissionService.class));

        try {
            assertLocale(domainId, Locale.SIMPLIFIED_CHINESE, "zh-CN", "本域全员", policyPanel, rolePanel, store);
            assertLocale(domainId, Locale.ENGLISH, "en", "Everyone in domain", policyPanel, rolePanel, store);
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
    }

    @Test
    void policyAndRoleSearchMatchReservedItemsByLocalizedDisplayNameInsteadOfStoredName() {
        String domainId = "d1";
        var jdbc = createSchema(domainId);
        var domainMemberPolicy = new DomainMemberPolicy(jdbc);

        SysPost reservedPolicy = new SysPost();
        reservedPolicy.setId("p-default");
        reservedPolicy.setDomainId(domainId);
        reservedPolicy.setPostName("域成员默认对象策略");
        reservedPolicy.setPostType(PolicyTypes.OBJECT);

        SysPost ordinaryLegacyNamedPolicy = new SysPost();
        ordinaryLegacyNamedPolicy.setId("p-legacy-named");
        ordinaryLegacyNamedPolicy.setDomainId(domainId);
        ordinaryLegacyNamedPolicy.setPostName("域成员扩展");
        ordinaryLegacyNamedPolicy.setPostType(PolicyTypes.OBJECT);

        SysPost regularPolicy = new SysPost();
        regularPolicy.setId("p-editors");
        regularPolicy.setDomainId(domainId);
        regularPolicy.setPostName("Editors");
        regularPolicy.setPostType(PolicyTypes.OBJECT);

        SysPostDao postDao = mock(SysPostDao.class);
        when(postDao.queryList(any())).thenReturn(List.of(reservedPolicy, ordinaryLegacyNamedPolicy, regularPolicy));
        var postSvc = new PostSvcImpl(postDao, mock(PostPermissionSvc.class), mock(SysRolePostRltDao.class), domainMemberPolicy);

        SysRole reservedRole = new SysRole();
        reservedRole.setId("r-member");
        reservedRole.setDomainId(domainId);
        reservedRole.setRoleName(DomainMemberPolicy.ROLE_NAME);
        reservedRole.setRoleType(DomainMemberPolicy.ROLE_TYPE);

        SysRole regularRole = new SysRole();
        regularRole.setId("r-analyst");
        regularRole.setDomainId(domainId);
        regularRole.setRoleName("Analyst");
        regularRole.setRoleType(0);

        SysRoleDao roleDao = mock(SysRoleDao.class);
        when(roleDao.queryList(any())).thenReturn(List.of(reservedRole, regularRole));
        var roleSvc = new RoleSvcImpl(
                mock(SysUserDao.class), roleDao, mock(SysRoleUserRltDao.class), mock(SysRolePostRltDao.class),
                postDao, mock(SysOrgRoleGrantDao.class), mock(DomainMembershipSvc.class), mock(SysDomainMembershipDao.class));

        try {
            LocaleContextHolder.setLocale(Locale.SIMPLIFIED_CHINESE);
            assertEquals(List.of("p-default"),
                    postSvc.getPostPage(1, 20, "本域全员", domainId).getData().stream().map(SysPost::getId).toList());
            assertEquals(List.of("p-legacy-named"),
                    postSvc.getPostPage(1, 20, "域成员", domainId).getData().stream().map(SysPost::getId).toList());
            assertEquals(List.of(),
                    postSvc.getPostPage(1, 20, "Everyone", domainId).getData());

            assertEquals(List.of("r-member"),
                    roleSvc.getRolePage(1, 20, "本域全员", domainId).getData().stream().map(SysRole::getId).toList());
            assertEquals(List.of(),
                    roleSvc.getRolePage(1, 20, "domain_member", domainId).getData());
            assertEquals(List.of(),
                    roleSvc.getRolePage(1, 20, "域成员", domainId).getData());

            LocaleContextHolder.setLocale(Locale.ENGLISH);
            assertEquals(List.of("p-editors", "p-default", "p-legacy-named"),
                    postSvc.getPostPage(1, 20, null, domainId).getData().stream().map(SysPost::getId).toList());
            assertEquals(List.of("p-default"),
                    postSvc.getPostPage(1, 20, "everyone", domainId).getData().stream().map(SysPost::getId).toList());
            assertEquals(List.of(),
                    postSvc.getPostPage(1, 20, "本域全员", domainId).getData());
            assertEquals(List.of("r-analyst", "r-member"),
                    roleSvc.getRolePage(1, 20, null, domainId).getData().stream().map(SysRole::getId).toList());
            assertEquals(List.of("r-member"),
                    roleSvc.getRolePage(1, 20, "Everyone", domainId).getData().stream().map(SysRole::getId).toList());
            assertEquals(List.of(),
                    roleSvc.getRolePage(1, 20, "domain_member", domainId).getData());
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
    }

    @Test
    void reservedRoleCountsActiveDomainMembersConsistentlyAcrossPolicyHeaderUsageAndObjectPermissions() {
        String domainId = "d1";
        var jdbc = createSchema(domainId);
        jdbc.execute("CREATE TABLE sys_user (id text PRIMARY KEY, active int)");
        jdbc.execute("CREATE TABLE sys_domain_membership (domain_id text, user_id text)");
        jdbc.execute("CREATE TABLE sys_role_user_rlt (role_id text, user_id text)");
        jdbc.update("INSERT INTO sys_user VALUES ('u1', 1), ('u2', 1), ('u3', 1), ('u-inactive', 0)");
        jdbc.update("INSERT INTO sys_domain_membership VALUES (?, 'u1'), (?, 'u2'), (?, 'u3'), (?, 'u-inactive')",
                domainId, domainId, domainId, domainId);
        jdbc.update("INSERT INTO sys_role_user_rlt VALUES ('r-analyst', 'u1')");

        var domainMemberPolicy = new DomainMemberPolicy(jdbc);
        var store = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);
        AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
        when(subjects.organizationRoleUsers(eq(domainId), any())).thenReturn(Map.of());

        var objectPermissions = new ObjectPermissionService(
                mock(AuthorizationService.class), mock(AuthorizationPolicies.class), store, subjects,
                mock(MemberPrincipalDirectory.class), mock(ApplicationCatalog.class),
                mock(ActionDao.class), mock(MetricViewDao.class), mock(FunctionDao.class),
                mock(WorkflowDao.class), mock(TaskStore.class));

        assertEquals(3, store.activeDomainMemberCount(domainId));
        assertEquals(Set.of("u1", "u2", "u3"), store.activeDomainMemberIds(domainId));
        assertEquals(Set.of("u1", "u2", "u3"),
                objectPermissions.effectiveUsersByRole(domainId, Set.of("r-member")).get("r-member"));
        assertEquals(3, objectPermissions.countPolicyAffectedUsers(domainId, Set.of("r-member")));
        // Deduplicates members who also hold an ordinary role linked to the same policy.
        assertEquals(3, objectPermissions.countPolicyAffectedUsers(domainId, Set.of("r-member", "r-analyst")));
        assertEquals(1, objectPermissions.countPolicyAffectedUsers(domainId, Set.of("r-analyst")));

        // Policy detail form (usageUserCount) and usage endpoint (userCount) read the same count.
        SysPost reservedPolicy = new SysPost();
        reservedPolicy.setId("p-default");
        reservedPolicy.setDomainId(domainId);
        reservedPolicy.setPostName("域成员默认对象策略");
        reservedPolicy.setPostType(PolicyTypes.OBJECT);
        SysRole reservedRole = new SysRole();
        reservedRole.setId("r-member");
        reservedRole.setDomainId(domainId);
        reservedRole.setRoleName(DomainMemberPolicy.ROLE_NAME);
        reservedRole.setRoleType(DomainMemberPolicy.ROLE_TYPE);

        SysPostDao postDao = mock(SysPostDao.class);
        when(postDao.getById("p-default")).thenReturn(reservedPolicy);
        SysRoleDao roleDao = mock(SysRoleDao.class);
        when(roleDao.getByIds(Set.of("r-member"))).thenReturn(List.of(reservedRole));
        AuthorizationService authz = mock(AuthorizationService.class);
        when(authz.resolveSubject(any())).thenReturn(new AuthorizationService.SubjectContext(
                new AuthorizationService.VerifiedIdentity(domainId, "u1", AuthorizationService.CredentialLimit.UNRESTRICTED),
                new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(
                        Set.of("r-member"), Set.of(), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of("p-default")));
        AuthorizationPolicies authPolicies = mock(AuthorizationPolicies.class);
        when(authPolicies.listObjectGrants(any(), eq("p-default"))).thenReturn(List.of());
        when(authPolicies.objectGrantRestrictions(any(), eq("p-default"))).thenReturn(Map.of());

        var policyPanel = new PermissionPolicyGovernancePanelSvc(
                mock(PostSvc.class), mock(PermissionPolicyDataForm.class), mock(PermissionPolicyObjectForm.class),
                authz, authPolicies, store, domainMemberPolicy,
                postDao, roleDao, mock(SysRolePostRltDao.class),
                mock(SysDataPermissionDao.class), mock(WorkflowStepGrantDao.class), mock(ActionDao.class),
                mock(MemberPermissionPolicyDirectory.class), objectPermissions);

        UserDetail actor = new UserDetail();
        actor.setId("u1");
        actor.setDomainId(domainId);
        GovernancePanelCopy copy = GovernancePanelCopy.of("zh-CN");

        JSONObject form = policyPanel.form(actor, "p-default", null, copy);
        assertEquals(1, form.getJSONObject("values").getIntValue("usageRoleCount"));
        assertEquals(3, form.getJSONObject("values").getIntValue("usageUserCount"));

        JSONObject usage = policyPanel.usage(actor, "p-default", copy);
        assertEquals(1, usage.getIntValue("roleCount"));
        assertEquals(3, usage.getIntValue("userCount"));
    }

    private static JdbcTemplate createSchema(String domainId) {
        var dataSource = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "");
        var jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("CREATE TABLE sys_post (id text PRIMARY KEY, domain_id text, post_type int, post_name text)");
        jdbc.execute("CREATE TABLE sys_role (id text PRIMARY KEY, domain_id text, role_name text, role_type int)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id text, post_id text, post_type int)");
        jdbc.execute("CREATE TABLE management_policy_operation (domain_id text, policy_id text, operation_id text)");
        jdbc.execute("""
                CREATE TABLE object_policy_grant (
                    domain_id text, policy_id text, target_kind text, target_key text, verb text, scope jsonb)
                """);
        jdbc.update("INSERT INTO sys_post VALUES ('p-default', ?, ?, '域成员默认对象策略'), ('p-default-mgmt', ?, ?, ?), ('p-editors', ?, ?, 'Editors')",
                domainId, PolicyTypes.OBJECT, domainId, PolicyTypes.MANAGEMENT, DomainMemberPolicy.MANAGEMENT_POLICY_NAME, domainId, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role VALUES ('r-member', ?, 'domain_member', ?), ('r-analyst', ?, 'Analyst', 0)",
                domainId, DomainMemberPolicy.ROLE_TYPE, domainId);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-member', 'p-default', ?), ('r-member', 'p-default-mgmt', ?), ('r-analyst', 'p-editors', ?)",
                PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT, PolicyTypes.OBJECT);
        return jdbc;
    }

    private static void assertLocale(
            String domainId,
            Locale locale,
            String langTag,
            String expectedReservedName,
            PermissionPolicyGovernancePanelSvc policyPanel,
            RoleGovernancePanelSvc rolePanel,
            JdbcAuthorizationStore store) {
        LocaleContextHolder.setLocale(locale);
        GovernancePanelCopy copy = GovernancePanelCopy.of(langTag);
        String expectedReservedDesc = copy.get("role.desc.domainMember");
        assertNotEquals("域成员", expectedReservedDesc);

        JSONArray policyRows = policyPanel.query(domainId, null, 1, 20, copy).getJSONArray("rows");
        JSONObject reservedPolicyRow = findRow(policyRows, "p-default");
        JSONObject reservedMgmtRow = findRow(policyRows, "p-default-mgmt");
        JSONObject regularPolicyRow = findRow(policyRows, "p-editors");
        assertEquals(expectedReservedName, reservedPolicyRow.getString("label"));
        assertEquals(expectedReservedName, reservedPolicyRow.getJSONObject("fields").getString("postName"));
        assertEquals(expectedReservedName, reservedMgmtRow.getString("label"));
        assertEquals(expectedReservedName, reservedMgmtRow.getJSONObject("fields").getString("postName"));
        assertTrue(reservedMgmtRow.getJSONObject("fields").getBooleanValue("isDomainMemberDefault"));
        assertEquals("Editors", regularPolicyRow.getString("label"));

        JSONArray roleRows = rolePanel.query(domainId, null, 1, 20, copy).getJSONArray("rows");
        JSONObject reservedRoleRow = findRow(roleRows, "r-member");
        JSONObject regularRoleRow = findRow(roleRows, "r-analyst");
        assertEquals(expectedReservedName, reservedRoleRow.getString("label"));
        assertEquals(expectedReservedName, reservedRoleRow.getJSONObject("fields").getString("roleName"));
        assertEquals(expectedReservedDesc, reservedRoleRow.getString("subtitle"));
        assertEquals(expectedReservedDesc, reservedRoleRow.getJSONObject("fields").getString("roleDesc"));
        assertEquals("Analyst", regularRoleRow.getString("label"));
        assertEquals("Business analyst role", regularRoleRow.getJSONObject("fields").getString("roleDesc"));

        JSONObject reservedRoleRecord = rolePanel.record(domainId, "r-member", copy);
        assertEquals(expectedReservedDesc, reservedRoleRecord.getString("subtitle"));
        assertEquals(expectedReservedDesc, reservedRoleRecord.getJSONObject("fields").getString("roleDesc"));

        JSONObject reservedRoleForm = rolePanel.form(domainId, "r-member", null, copy);
        assertEquals(expectedReservedDesc, reservedRoleForm.getJSONObject("values").getString("roleDesc"));

        JSONArray resolvedOptions = rolePanel.resolve(domainId, List.of("r-member", "r-analyst"), copy).getJSONArray("options");
        assertEquals(expectedReservedDesc, resolvedOptions.getJSONObject(0).getString("description"));
        assertEquals("Business analyst role", resolvedOptions.getJSONObject(1).getString("description"));

        assertEquals(
                Map.of("p-default", expectedReservedName, "p-editors", "Editors"),
                store.domainObjectPolicyNames(domainId));
        assertEquals(
                Map.of("r-member", expectedReservedName, "r-analyst", "Analyst"),
                store.domainRoleNames(domainId));
    }

    private static JSONObject findRow(JSONArray rows, String id) {
        for (int i = 0; i < rows.size(); i++) {
            JSONObject row = rows.getJSONObject(i);
            if (id.equals(row.getString("primaryKey"))) {
                return row;
            }
        }
        throw new AssertionError("Missing record " + id);
    }
}
