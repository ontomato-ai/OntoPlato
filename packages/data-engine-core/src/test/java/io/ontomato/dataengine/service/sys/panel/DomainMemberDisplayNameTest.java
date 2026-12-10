package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.ActionDao;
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
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

class DomainMemberDisplayNameTest {

    @Test
    void reservedRoleAndPolicyDisplayLocalizedDomainWideNameAcrossListsAndGraphs() {
        String domainId = "d1";
        var dataSource = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "");
        var jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("CREATE TABLE sys_post (id text PRIMARY KEY, domain_id text, post_type int, post_name text)");
        jdbc.execute("CREATE TABLE sys_role (id text PRIMARY KEY, domain_id text, role_name text, role_type int)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id text, post_id text, post_type int)");
        jdbc.execute("CREATE TABLE management_policy_group (domain_id text, policy_id text, group_id text)");
        jdbc.execute("""
                CREATE TABLE object_policy_grant (
                    domain_id text, policy_id text, target_kind text, target_key text, verb text, scope jsonb)
                """);
        jdbc.update("INSERT INTO sys_post VALUES ('p-default', ?, ?, '域成员默认对象策略'), ('p-editors', ?, ?, 'Editors')",
                domainId, PolicyTypes.OBJECT, domainId, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role VALUES ('r-member', ?, 'domain_member', ?), ('r-analyst', ?, 'Analyst', 0)",
                domainId, DomainMemberPolicy.ROLE_TYPE, domainId);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('r-member', 'p-default', ?), ('r-analyst', 'p-editors', ?)",
                PolicyTypes.OBJECT, PolicyTypes.OBJECT);

        var domainMemberPolicy = new DomainMemberPolicy(jdbc);
        var store = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);

        SysPostInfo reservedPolicy = new SysPostInfo();
        reservedPolicy.setId("p-default");
        reservedPolicy.setDomainId(domainId);
        reservedPolicy.setPostName("域成员默认对象策略");
        reservedPolicy.setPostType(PolicyTypes.OBJECT);

        SysPostInfo regularPolicy = new SysPostInfo();
        regularPolicy.setId("p-editors");
        regularPolicy.setDomainId(domainId);
        regularPolicy.setPostName("Editors");
        regularPolicy.setPostType(PolicyTypes.OBJECT);

        PostSvc postSvc = mock(PostSvc.class);
        Page<SysPostInfo> postPage = new Page<>();
        postPage.setData(List.of(reservedPolicy, regularPolicy));
        postPage.setTotalRows(2);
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
                mock(SysPostDao.class), mock(SysRoleDao.class), rolePostDao, roleUserDao,
                dataPermissionDao, mock(WorkflowStepGrantDao.class), mock(ActionDao.class),
                mock(MemberPermissionPolicyDirectory.class), mock(ObjectPermissionService.class));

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

        RoleSvc roleSvc = mock(RoleSvc.class);
        Page<SysRole> rolePage = new Page<>();
        rolePage.setData(List.of(reservedRole, regularRole));
        rolePage.setTotalRows(2);
        when(roleSvc.getRolePage(1, 20, null, domainId)).thenReturn(rolePage);

        var rolePanel = new RoleGovernancePanelSvc(
                roleSvc, mock(SysRoleDao.class), roleUserDao, rolePostDao, mock(SysOrgRoleGrantDao.class),
                membershipDao, mock(SysUserDao.class), mock(SysPostDao.class), mock(TransactionTemplate.class),
                new ManagementOperations(List.of()), mock(WorkflowStepGrantDao.class), mock(WorkflowDao.class),
                store, dataPermissionDao, mock(PermissionPolicyObjectForm.class), mock(AdminService.class),
                mock(ObjectPermissionService.class));

        try {
            assertLocale(domainId, Locale.SIMPLIFIED_CHINESE, "zh-CN", "本域全员", policyPanel, rolePanel, store);
            assertLocale(domainId, Locale.ENGLISH, "en", "Everyone in domain", policyPanel, rolePanel, store);
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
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

        JSONArray policyRows = policyPanel.query(domainId, null, 1, 20, copy).getJSONArray("rows");
        JSONObject reservedPolicyRow = findRow(policyRows, "p-default");
        JSONObject regularPolicyRow = findRow(policyRows, "p-editors");
        assertEquals(expectedReservedName, reservedPolicyRow.getString("label"));
        assertEquals(expectedReservedName, reservedPolicyRow.getJSONObject("fields").getString("postName"));
        assertEquals("Editors", regularPolicyRow.getString("label"));

        JSONArray roleRows = rolePanel.query(domainId, null, 1, 20, copy).getJSONArray("rows");
        JSONObject reservedRoleRow = findRow(roleRows, "r-member");
        JSONObject regularRoleRow = findRow(roleRows, "r-analyst");
        assertEquals(expectedReservedName, reservedRoleRow.getString("label"));
        assertEquals(expectedReservedName, reservedRoleRow.getJSONObject("fields").getString("roleName"));
        assertEquals("Analyst", regularRoleRow.getString("label"));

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
